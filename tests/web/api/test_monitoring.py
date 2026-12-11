import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, inspect, update
from sqlalchemy.orm import sessionmaker

from src.data.controller.db_controller import DbController
from src.data.dao import point_mapping_dao
from src.data.model import Channel, Dlt698Point, MonitoringEntry, OpcUaPoint, PointMapping, PointYc, PointYx
from src.data.model.monitoring_entry import MonitoringIec61850Point
from src.data.service import monitoring_service as board
from src.device.auto_read.models import AutoReadConfig
from src.device.core import monitoring_trends
from src.device.core.device import Device
from src.device.core.monitoring_trends import MonitoringTrendHistory
from src.device.core.point.point_manager import PointManager
from src.device.core.point.point_operator import PointOperator
from src.device.protocol.dlt698_handler import Dlt698Handler
from src.device.protocol.dnp3_handler import DNP3ClientHandler
from src.device.protocol.iec104_handler import IEC104ClientHandler
from src.device.protocol.modbus_handler import ModbusClientHandler, ModbusServerHandler
from src.device.protocol.opcua_handler import OpcUaClientHandler
from src.enums.modbus_def import ProtocolType
from src.enums.point_data import Yc, Yx
from src.proto.dlt698.codec import to_native
from src.proto.dlt698.runtime import Dlt698Runtime
from src.proto.dlt698.schema import Data, Dlt698Config, Point
from src.web.api.exceptions import ValidationError
from src.web.api.monitoring import (
    AddMonitorEntries,
    MonitorSnapshotRequest,
    MonitorValueUpdate,
    add_entries,
    clear_entries,
    entry_details,
    list_candidates,
    remove_entry,
    set_entry_value,
    snapshots,
    trends,
)


@pytest.fixture
def storage(tmp_path, monkeypatch):
    controller = DbController()
    assert controller.init_sqlite_db(str(tmp_path / "monitoring.db"))
    factory = sessionmaker(controller.engine, expire_on_commit=False)
    monkeypatch.setattr(board, "local_session", factory)
    with factory.begin() as session:
        session.add_all(
            [
                Channel(id=11, code="PCS", name="PCS-01", protocol_type=1, conn_type=1),
                Channel(id=12, code="MTR", name="MTR-01", protocol_type=2, conn_type=1),
                Channel(id=13, code="BMS", name="BMS-01", protocol_type=7, conn_type=1),
            ]
        )
    with factory.begin() as session:
        session.add_all(
            [
                PointYc(
                    id=20,
                    channel_id=11,
                    code="P",
                    name="PCS power",
                    rtu_addr=1,
                    reg_addr="0x1",
                    min_limit=0,
                    max_limit=100,
                ),
                PointYc(
                    id=21,
                    channel_id=11,
                    code="P",
                    name="PCS power 2",
                    rtu_addr=2,
                    reg_addr="0x1",
                    min_limit=0,
                    max_limit=100,
                ),
                PointYx(id=20, channel_id=12, code="P", name="Breaker", rtu_addr=1, reg_addr="0x1"),
                OpcUaPoint(
                    id=20,
                    channel_id=13,
                    point_type=1,
                    point_code="P",
                    point_name="Relay",
                    attribute_code="Relay",
                    node_id="ns=2;s=Relay",
                    namespace_uri="urn:plant",
                    data_type="Boolean",
                    sampling_interval_ms=1000,
                    initial_value=False,
                ),
            ]
        )
    yield factory
    controller.close_db()


@pytest.mark.asyncio
async def test_monitoring_value_targets_exact_station_and_rechecks_client_access(storage):
    entry_id = board.add_entries([board.PointReference(11, "yc", 21)])["added"][0]
    first = Yc(code="P", address="0x1", rtu_addr="1")
    second = Yc(code="P", address="0x1", rtu_addr="2")
    manager = PointManager()
    manager.add_point(1, first)
    manager.add_point(2, second)
    handler = ModbusServerHandler()
    handler.write_value_async = AsyncMock(return_value=True)
    device = SimpleNamespace(
        protocol_handler=handler,
        protocol_type=ProtocolType.ModbusTcpServer,
        point_manager=manager,
        is_protocol_running=lambda: True,
        log=SimpleNamespace(info=lambda _: None),
    )
    device.point_operator = PointOperator(device)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(device_controller=SimpleNamespace(get_device_by_id=lambda _: device)))
    )

    await set_entry_value(entry_id, MonitorValueUpdate(value="42"), request)
    handler.write_value_async.assert_awaited_once_with(second, 42)
    assert first.value == 0 and second.value == 42

    client = ModbusClientHandler()
    client.write_value_async = AsyncMock(return_value=True)
    device.protocol_handler = client
    device.protocol_type = ProtocolType.ModbusTcpClient
    second.func_code = 4
    with pytest.raises(ValidationError, match="不可写"):
        await set_entry_value(entry_id, MonitorValueUpdate(value="50"), request)
    client.write_value_async.assert_not_awaited()
    assert second.value == 42
    second.func_code = 3
    await set_entry_value(entry_id, MonitorValueUpdate(value="50"), request)
    client.write_value_async.assert_awaited_once_with(second, 50)


@pytest.mark.asyncio
async def test_monitoring_details_show_formula_from_both_endpoints(storage, monkeypatch):
    ids = board.add_entries([board.PointReference(11, "yc", 20), board.PointReference(12, "yx", 20)])["added"]
    with storage.begin() as session:
        session.add(
            PointMapping(
                device_name="MTR-01",
                target_point_code="P",
                source_point_codes='[{"device_name":"PCS-01","point_code":"P","alias":"power"}]',
                formula="power > 10",
                enable=False,
            )
        )
    monkeypatch.setattr(point_mapping_dao, "local_session", storage)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(device_controller=SimpleNamespace(get_device_by_id=lambda _: None)))
    )
    source, target = [(await entry_details(entry_id, request)).data for entry_id in ids]
    assert source["write_type"] is None
    assert source["mappings"][0]["is_source"] and target["mappings"][0]["is_target"]
    assert not source["mappings"][0]["enabled"]
    assert source["mappings"][0]["sources"][0]["alias"] == "power"
    assert target["mappings"][0]["formula"] == "power > 10"


@pytest.mark.asyncio
async def test_monitoring_opcua_client_checks_live_node_access(storage):
    entry_id = board.add_entries([board.PointReference(13, "opcua", 20)])["added"][0]
    handler = OpcUaClientHandler()
    handler.client = SimpleNamespace(
        writable_point_node=AsyncMock(return_value=("ns=4;s=Relay", "Boolean")),
        write=AsyncMock(),
    )
    device = SimpleNamespace(protocol_handler=handler, is_protocol_running=lambda: True)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(device_controller=SimpleNamespace(get_device_by_id=lambda _: device)))
    )
    await set_entry_value(entry_id, MonitorValueUpdate(value=False), request)
    handler.client.writable_point_node.assert_awaited_once_with("urn:plant", "ns=2;s=Relay")
    handler.client.write.assert_awaited_once_with("ns=4;s=Relay", False)

    handler.client.writable_point_node.return_value = None
    with pytest.raises(ValidationError, match="不可写"):
        await set_entry_value(entry_id, MonitorValueUpdate(value=True), request)
    handler.client.write.assert_awaited_once()


def test_cross_device_idempotent_commit_and_removed_source_identity(storage):
    targets = [board.PointReference(11, "yc", 20), board.PointReference(12, "yx", 20)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, retry = executor.map(board.add_entries, [targets, targets])
    assert sorted([len(first["added"]), len(retry["added"])]) == [0, 2]
    assert board.candidates(11, "POWER", "analog", 0, 1)["total"] == 2
    assert board.candidates(11, "POWER", "analog", 0, 1)["items"][0]["already_added"]
    result = board.add_entries([board.PointReference(11, "yc", 21), board.PointReference(13, "opcua", 99)])
    assert result["issues"] == [{"channel_id": 13, "source": "opcua", "point_id": 99, "reason": "missing"}]
    assert len(board.entries()) == 2

    source_entry = next(entry for entry in board.entries() if entry.channel_id == 11)
    assert board.set_pinned(source_entry.id, True)
    with storage.begin() as session:
        session.execute(update(PointYc).where(PointYc.id == 20).values(name="Renamed power"))
    assert board.entry_data(board.entries()[0])["name"] == "Renamed power"
    with storage.begin() as session:
        session.execute(delete(PointYc).where(PointYc.id == 20))
        session.add(
            PointYc(
                id=20,
                channel_id=11,
                code="P",
                name="Replacement",
                rtu_addr=1,
                reg_addr="0x1",
                min_limit=0,
                max_limit=100,
            )
        )
    assert board.entry_data(board.entries()[0])["available"] is False
    assert not board.candidates(11, "Replacement", None, 0, 20)["items"][0]["already_added"]
    assert len(board.add_entries(targets)["added"]) == 1
    board.remove_entry(source_entry.id)
    with storage() as session:
        assert session.get(PointYc, 20).name == "Replacement"


@pytest.mark.asyncio
async def test_add_points_saves_pin_preferences_in_the_same_batch(storage):
    pinned = {"channel_id": 11, "source": "yc", "point_id": 20, "pinned": True}
    regular = {"channel_id": 13, "source": "opcua", "point_id": 20}
    missing = {**pinned, "point_id": 99}
    invalid = await add_entries(AddMonitorEntries.model_validate({"points": [pinned, missing]}))
    assert invalid.data["issues"][0]["reason"] == "missing"
    assert board.entries() == []

    body = AddMonitorEntries.model_validate({"points": [pinned, {**pinned, "pinned": False}, regular]})
    result = await add_entries(body)
    ids = result.data["added"]
    assert len(ids) == 2
    assert [entry.pinned for entry in board.entries(ids)] == [True, False]

    retry = AddMonitorEntries.model_validate({"points": [{**pinned, "pinned": False}, {**regular, "pinned": True}]})
    result = await add_entries(retry)
    assert result.data == {"added": [], "already_added": ids, "issues": []}
    assert [entry.pinned for entry in board.entries(ids)] == [True, False]


@pytest.mark.asyncio
async def test_clear_board_removes_all_references_and_allows_points_to_be_added_again(storage):
    references = [board.PointReference(11, "yc", 20), board.PointReference(13, "opcua", 20)]
    orphaned = board.PointReference(12, "yx", 20)
    added = board.add_entries([*references, orphaned])["added"]
    assert board.set_pinned(added[0], True)
    with storage.begin() as session:
        session.delete(session.get(PointYx, 20))

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(monitoring_trends=MonitoringTrendHistory())))
    assert (await clear_entries(request)).data == {"deleted_count": 3}
    assert (await clear_entries(request)).data == {"deleted_count": 0}
    assert board.entries() == []
    with storage() as session:
        assert session.get(PointYc, 20).name == "PCS power"
        assert session.get(OpcUaPoint, 20).point_name == "Relay"
    assert all(not item["already_added"] for item in board.candidates(11, "", None, 0, 10)["items"])
    result = board.add_entries(references)
    assert len(result["added"]) == 2
    assert not set(result["added"]) & set(added)
    assert all(not entry.pinned for entry in board.entries())


@pytest.mark.asyncio
async def test_backend_sampler_collects_without_a_page_and_serves_history_to_each_view(storage, monkeypatch):
    entry_id = board.add_entries([board.PointReference(11, "yc", 20, pinned=True)])["added"][0]
    board.add_entries([board.PointReference(11, "yc", 21)])
    point = Yc(rtu_addr="1", code="P", address="0x1", value=42)
    device = SimpleNamespace(
        protocol_type=ProtocolType.ModbusTcpServer,
        protocol_handler=None,
        point_manager=SimpleNamespace(yc_dict={1: [point]}, yx_dict={}),
        is_protocol_running=lambda: True,
    )
    controller = SimpleNamespace(get_device_by_id=lambda _: device)
    history = MonitoringTrendHistory()
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                device_controller=controller,
                monitoring_trends=history,
            )
        )
    )
    await snapshots(MonitorSnapshotRequest(ids=[entry_id]), request)
    assert (await trends(request, None)).data["series"] == {}

    collected = asyncio.Event()
    read = monitoring_trends.read_snapshots

    async def signal_after_read(controller, entries):
        result = await read(controller, entries)
        collected.set()
        return result

    monkeypatch.setattr(monitoring_trends, "read_snapshots", signal_after_read)
    history.start(controller)
    try:
        await asyncio.wait_for(collected.wait(), timeout=2)
    finally:
        await history.close()

    first = (await trends(request, None)).data
    reloaded = (await trends(request, None)).data
    assert first["series"] == reloaded["series"]
    assert [entry[0] for entry in first["series"].items()] == [entry_id]
    assert first["series"][entry_id][0]["value"] == 42
    assert (await trends(request, first["cursor"])).data["series"] == {}

    replacement = MonitoringTrendHistory()
    assert replacement.read(first["cursor"])["reset"]
    assert replacement.read(None)["series"] == {}


@pytest.mark.asyncio
async def test_history_delta_expires_and_does_not_bridge_failed_samples(storage, monkeypatch):
    entry_id = board.add_entries([board.PointReference(11, "yc", 20, pinned=True)])["added"][0]
    start = datetime.now(UTC)

    class Clock(datetime):
        current = start

        @classmethod
        def now(cls, tz=None):
            return cls.current

    async def read(_controller, _entries):
        return {"observed_at": Clock.current, "items": [item]}

    item = {"id": entry_id, "value": 0, "status": "normal"}
    monkeypatch.setattr(monitoring_trends, "datetime", Clock)
    monkeypatch.setattr(monitoring_trends, "read_snapshots", read)
    history = MonitoringTrendHistory()
    await history.collect(None)
    first = history.read(None)
    assert first["series"][entry_id][0]["value"] == 0

    Clock.current = start + timedelta(seconds=2)
    item.update(value=None, status="offline")
    await history.collect(None)
    Clock.current = start + timedelta(seconds=4)
    item.update(value=11, status="normal")
    await history.collect(None)
    delta = history.read(first["cursor"])
    assert not delta["reset"]
    assert delta["series"][entry_id] == [{"timestamp": Clock.current, "value": 11, "breakBefore": True}]

    Clock.current = start + timedelta(minutes=30, seconds=1)
    assert [point["value"] for point in history.read(None)["series"][entry_id]] == [11]
    Clock.current = start + timedelta(minutes=30, seconds=5)
    assert history.read(None)["series"] == {}


@pytest.mark.asyncio
async def test_removing_a_point_cannot_be_undone_by_inflight_sampling(storage, monkeypatch):
    entry_id = board.add_entries([board.PointReference(11, "yc", 20, pinned=True)])["added"][0]
    history = MonitoringTrendHistory()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(monitoring_trends=history)))
    entered = asyncio.Event()
    release = asyncio.Event()

    async def read(_controller, _entries):
        entered.set()
        await release.wait()
        return {"observed_at": datetime.now(UTC), "items": [{"id": entry_id, "value": 42, "status": "normal"}]}

    monkeypatch.setattr(monitoring_trends, "read_snapshots", read)
    initial = history.read(None)
    pending = asyncio.create_task(history.collect(None))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        await remove_entry(entry_id, request)
    finally:
        release.set()
        await pending
    result = history.read(initial["cursor"])
    assert result["reset"]
    assert result["series"] == {}


@pytest.mark.asyncio
async def test_board_api_returns_live_values_without_collapsing_stations_or_protocols(storage):
    modbus_points = [Yc(rtu_addr=str(station), code="P", address="0x1") for station in (1, 2)]
    reading_time = datetime.now(UTC) - timedelta(seconds=2)
    modbus_points[0].last_sample_at = reading_time
    modbus_points[0].value = 0
    modbus_points[0].is_valid = True
    assert modbus_points[0].last_sample_at > reading_time
    modbus_points[1].value = 42
    modbus_points[1].is_valid = True
    manager = PointManager()
    manager.yc_dict = {point.rtu_addr: [point] for point in modbus_points}
    modbus = SimpleNamespace(
        protocol_type=ProtocolType.ModbusTcpClient,
        protocol_handler=None,
        point_manager=manager,
        is_protocol_running=lambda: True,
        auto_read_manager=SimpleNamespace(current_config=lambda: None),
    )
    iec_point = Yx(code="P", rtu_addr="1", address="0x1")
    iec_handler = IEC104ClientHandler()
    iec_handler._received_samples[iec_point] = (1.0, 0, reading_time)
    iec = SimpleNamespace(
        protocol_type=ProtocolType.Iec104Client,
        protocol_handler=iec_handler,
        point_manager=SimpleNamespace(yx_dict={1: [iec_point]}, yc_dict={}),
        is_protocol_running=lambda: True,
    )
    ua_handler = OpcUaClientHandler()
    cached_sample = {
        "value": False,
        "status_code": "Good",
        "source_timestamp": reading_time.isoformat(),
    }
    ua_handler.client = SimpleNamespace(cached_point_sample=lambda *_args: cached_sample)
    ua = SimpleNamespace(protocol_handler=ua_handler, is_protocol_running=lambda: True)
    devices = {11: modbus, 12: iec, 13: ua}
    controller = SimpleNamespace(get_device_by_id=devices.get)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(device_controller=controller)))
    candidates = (await list_candidates(11, limit=1, offset=1)).data
    assert candidates["total"] == 2 and candidates["items"][0]["station"] == 2
    body = AddMonitorEntries.model_validate(
        {
            "points": [
                {"channel_id": 11, "source": "yc", "point_id": 20},
                {"channel_id": 11, "source": "yc", "point_id": 21},
                {"channel_id": 12, "source": "yx", "point_id": 20},
                {"channel_id": 13, "source": "opcua", "point_id": 20},
            ],
        }
    )
    ids = (await add_entries(body)).data["added"]
    live = (await snapshots(MonitorSnapshotRequest(ids=ids), request)).data["items"]
    assert [item["value"] for item in live] == [0, 42, 1, False]
    assert live[3]["value"] is False
    assert all(item["status"] == "normal" and item["sampled_at"] for item in live)

    older = datetime.now(UTC) - timedelta(seconds=30)
    for point in modbus_points:
        point.last_sample_at = older
    modbus.auto_read_manager.current_config = lambda: AutoReadConfig(slave_id=1)
    modbus.auto_read_manager.is_running = lambda: True
    modbus._select_auto_read_points = lambda _config: modbus_points[:1]
    devices.pop(12)
    errors = (await snapshots(MonitorSnapshotRequest(ids=ids), request)).data["items"]
    assert [item["status"] for item in errors] == ["stale", "normal", "offline", "normal"]
    assert errors[0]["value"] is None and errors[0]["sampled_at"] == older


@pytest.mark.asyncio
async def test_one_snapshot_batch_covers_hundred_points_across_ten_devices(storage):
    references = []
    devices = {}
    with storage.begin() as session:
        for channel_id in range(100, 110):
            session.add(Channel(id=channel_id, code=f"C{channel_id}", name=f"Device {channel_id}", conn_type=2))
            session.flush()
            points = []
            for address in range(1, 11):
                point_id = channel_id * 100 + address
                code = f"P{address}"
                session.add(
                    PointYc(
                        id=point_id,
                        channel_id=channel_id,
                        code=code,
                        name=code,
                        rtu_addr=1,
                        reg_addr=hex(address),
                        min_limit=0,
                        max_limit=100,
                    )
                )
                references.append(board.PointReference(channel_id, "yc", point_id))
                points.append(Yc(code=code, rtu_addr="1", address=hex(address), value=address))
            if channel_id != 109:
                devices[channel_id] = SimpleNamespace(
                    protocol_type=ProtocolType.ModbusTcpServer,
                    protocol_handler=None,
                    point_manager=SimpleNamespace(yc_dict={1: points}, yx_dict={}),
                    is_protocol_running=lambda: True,
                )

    requests = []

    def get_device(channel_id):
        requests.append(channel_id)
        return devices.get(channel_id)

    controller = SimpleNamespace(get_device_by_id=get_device)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(device_controller=controller)))
    result = await add_entries(AddMonitorEntries(points=references))
    response = await snapshots(MonitorSnapshotRequest(ids=result.data["added"]), request)
    items = response.data["items"]
    assert len(items) == 100
    assert requests == list(range(100, 110))
    assert [item["value"] for item in items[:90]] == list(range(1, 11)) * 9
    assert all(item["status"] == "offline" for item in items[90:])


@pytest.mark.parametrize(
    ("protocol", "handler_type"),
    [
        (3, ProtocolType.Dlt645Client),
        (3, ProtocolType.Dlt645Server),
        (4, ProtocolType.Iec61850Client),
        (4, ProtocolType.Iec61850Server),
        (5, ProtocolType.Dnp3Client),
        (5, ProtocolType.Dnp3Server),
        (6, ProtocolType.Iec101Client),
        (6, ProtocolType.Iec101Server),
    ],
)
@pytest.mark.asyncio
async def test_add_and_read_new_shared_point_protocols(storage, protocol, handler_type):
    is_client = handler_type.value.endswith("Client")
    conn = (0 if is_client else 3) if protocol in (3, 6) else (1 if is_client else 2)
    address = "LD0/MMXU1.TotW.mag.f" if protocol == 4 else "0x1"
    with storage.begin() as session:
        session.add(Channel(id=14, code="OTHER", name="Other Device", protocol_type=protocol, conn_type=conn))
        session.flush()
        session.add(PointYc(id=25, channel_id=14, code="P", name="Power", reg_addr=address, min_limit=0, max_limit=100))
        if protocol == 4:
            session.add(PointYx(id=25, channel_id=14, code="OLD", name="Foreign point", reg_addr="0x1"))

    candidates = (await list_candidates(14)).data
    assert candidates["supported"] and candidates["total"] == 1
    assert candidates["items"][0]["point_id"] == 25
    reference = board.PointReference(14, "yc", 25)
    if protocol == 4:
        rejected = board.add_entries([reference, board.PointReference(14, "yx", 25)])
        assert rejected["issues"][0]["reason"] == "unsupported"
        assert not rejected["added"]
    ids = (await add_entries(AddMonitorEntries(points=[reference]))).data["added"]
    point = Yc(code="P", address=address, rtu_addr="1")
    manager = PointManager()
    manager.add_point(1, point)
    handler = DNP3ClientHandler() if handler_type == ProtocolType.Dnp3Client else None
    device = SimpleNamespace(
        protocol_type=handler_type,
        protocol_handler=handler,
        point_manager=manager,
        is_protocol_running=lambda: True,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(device_controller=SimpleNamespace(get_device_by_id=lambda _: device)))
    )
    if is_client:
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["status"] == "pending"
    point.value = 42
    point.is_valid = True
    response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
    item = response.data["items"][0]
    assert item["status"] == "normal" and item["value"] == 42 and item["sampled_at"] == point.last_sample_at

    if protocol == 6:
        point.iec_quality_value = 16
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["status"] == "bad_quality"
    if handler:
        stale = {"stale": True, "flags": 1, "received_at": 1.0}
        fresh = {"valid": True, "flags": 1, "received_at": 2.0}
        handler._client = SimpleNamespace(read_point_metadata=lambda _, group: stale if group == 30 else fresh)
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["status"] == "normal"
        assert response.data["items"][0]["sampled_at"] == datetime.fromtimestamp(2.0, UTC)
        handler._client = SimpleNamespace(read_point_metadata=lambda *_: stale)
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["status"] == "stale"


@pytest.mark.parametrize("role", ["client", "server"])
@pytest.mark.asyncio
async def test_iec61850_loaded_icd_points_are_available_without_legacy_rows(storage, tmp_path, monkeypatch, role):
    model = tmp_path / "monitor.icd"
    model.write_text(
        """
        <SCL xmlns="http://www.iec.ch/61850/2003/SCL">
          <Header id="Monitor"/>
          <IED name="MON"><AccessPoint name="AP1"><Server><LDevice inst="LD0">
            <LN0 lnClass="LLN0" lnType="LLN0Type"/>
            <LN lnClass="MMXU" inst="1" lnType="MeterType"/>
            <LN lnClass="XCBR" inst="1" lnType="BreakerType"/>
          </LDevice></Server></AccessPoint></IED>
          <DataTypeTemplates>
            <LNodeType id="LLN0Type" lnClass="LLN0"/>
            <LNodeType id="MeterType" lnClass="MMXU"><DO name="TotW" type="MeasuredValue"/></LNodeType>
            <LNodeType id="BreakerType" lnClass="XCBR"><DO name="Pos" type="Position"/></LNodeType>
            <DOType id="MeasuredValue" cdc="MV">
              <DA name="mag" fc="MX" bType="Struct" type="AnalogueValue"/>
              <DA name="q" fc="MX" bType="Quality"/>
            </DOType>
            <DAType id="AnalogueValue"><BDA name="f" bType="FLOAT32"/></DAType>
            <DOType id="Position" cdc="DPC">
              <DA name="stVal" fc="ST" bType="Dbpos"/>
              <DA name="Oper" fc="CO" bType="Struct" type="OperateValue"/>
            </DOType>
            <DAType id="OperateValue"><BDA name="ctlVal" bType="BOOLEAN"/></DAType>
          </DataTypeTemplates>
        </SCL>
        """,
        encoding="utf-8",
    )
    with storage.begin() as session:
        session.add(
            Channel(id=14, code="MON", name="IEC 61850", protocol_type=4, conn_type=1 if role == "client" else 2)
        )

    protocol = ProtocolType.Iec61850Client if role == "client" else ProtocolType.Iec61850Server
    device = Device(protocol)
    device.device_id = 14
    device.model_name = "MON"
    device.initProtocol()
    controller = SimpleNamespace(get_device_by_id={14: device}.get)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                device_controller=controller,
                monitoring_trends=MonitoringTrendHistory(),
            )
        )
    )
    assert (await list_candidates(14, request=request)).data["total"] == 0
    assert device.load_iec61850_model(str(model))
    assert device.iec61850_model_loaded

    catalog = (await list_candidates(14, request=request)).data
    assert catalog["total"] == 2
    points = {item["kind"]: item for item in catalog["items"]}
    assert points["analog"]["point_id"].endswith("/MMXU1.TotW.mag.f")
    assert points["digital"]["point_id"].endswith("/XCBR1.Pos.stVal")
    assert all(item["source"] == "iec61850" for item in catalog["items"])
    filtered = (await list_candidates(14, kind="analog", search="TotW.mag", request=request)).data
    assert [item["point_id"] for item in filtered["items"]] == [points["analog"]["point_id"]]

    selections = [
        {key: point[key] for key in ("channel_id", "source", "point_id")}
        for point in (points["analog"], points["digital"])
    ]
    selections[0]["pinned"] = True
    body = AddMonitorEntries.model_validate({"points": selections})
    added = (await add_entries(body, request)).data
    assert added["issues"] == []
    ids = added["added"]
    assert len(ids) == 2
    assert (await add_entries(body, request)).data["already_added"] == ids
    assert all(item["already_added"] for item in (await list_candidates(14, request=request)).data["items"])
    offline = (await snapshots(MonitorSnapshotRequest(ids=ids), request)).data["items"]
    assert [item["status"] for item in offline] == ["offline", "offline"]
    assert [item["pinned"] for item in offline] == [True, False]

    assert device.load_iec61850_model(str(model))
    monkeypatch.setattr(device, "is_protocol_running", lambda: True)
    power = next(point for point in device.point_manager.get_all_points() if str(point.address).endswith(".mag.f"))
    state = next(point for point in device.point_manager.get_all_points() if str(point.address).endswith(".stVal"))
    if role == "server":
        monkeypatch.setattr(device.protocol_handler, "read_value", lambda point: 42.5 if point is power else 1)
    else:
        power.value, state.value = 42.5, 1
        power.is_valid = state.is_valid = True
    readings = (await snapshots(MonitorSnapshotRequest(ids=ids), request)).data["items"]
    assert [(item["status"], item["value"]) for item in readings] == [("normal", 42.5), ("normal", 1)]
    assert all(item["available"] for item in readings)
    assert (await remove_entry(ids[0], request)).data is True

    with storage() as session:
        assert session.get(MonitoringIec61850Point, ids[0]) is None
        assert session.get(MonitoringIec61850Point, ids[1]).kind == "digital"
        assert session.query(PointYc).filter_by(channel_id=14).count() == 0
        assert session.query(PointYx).filter_by(channel_id=14).count() == 0


@pytest.mark.parametrize("role", ["client", "server"])
@pytest.mark.asyncio
async def test_dlt698_candidates_and_samples_use_typed_runtime_values(storage, role):
    definitions = [
        Point(
            code="Hz",
            name="Frequency",
            oad="200F0200",
            data_type="UInt16",
            unit="Hz",
            scaler=-2,
            initial_value=Data(type="UInt16", value="5000"),
        ).model_dump(),
        Point(
            code="E",
            name="Energy",
            oad="FE010200",
            data_type="UInt64",
            scaler=-2,
            initial_value=Data(type="UInt64", value="18446744073709551615"),
        ).model_dump(),
        Point(
            code="B",
            name="Status",
            oad="FE020200",
            data_type="Boolean",
            initial_value=Data(type="Boolean", value=False),
        ).model_dump(),
        Point(
            code="S",
            name="Structure",
            oad="FE030200",
            data_type="Structure",
            initial_value=Data(type="Structure", value=[]),
        ).model_dump(),
    ]
    with storage.begin() as session:
        session.add(Channel(id=14, code="METER", name="Meter", protocol_type=8, conn_type=1 if role == "client" else 2))
        session.flush()
        session.add_all(
            Dlt698Point(id=i, channel_id=14, code=d["code"], definition=d) for i, d in enumerate(definitions, 21)
        )
    candidates = (await list_candidates(14)).data
    assert candidates["supported"] and candidates["total"] == 3
    assert (await list_candidates(14, kind="digital")).data["items"][0]["code"] == "B"
    assert (await list_candidates(14, search="frequency")).data["items"][0]["unit"] == "Hz"
    refs = [board.PointReference(14, "dlt698", i) for i in range(21, 24)]
    assert board.add_entries([board.PointReference(14, "dlt698", 24)])["issues"][0]["reason"] == "unsupported"
    ids = (await add_entries(AddMonitorEntries(points=refs))).data["added"]
    assert board.add_entries(refs)["already_added"] == ids

    handler = Dlt698Handler()
    handler.runtime = runtime = Dlt698Runtime(Dlt698Config(role=role), {}, definitions)
    device = SimpleNamespace(protocol_handler=handler, is_protocol_running=lambda: True)
    controller = SimpleNamespace(get_device_by_id=lambda _: device)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(device_controller=controller)))

    if role == "client":
        runtime._read_one = AsyncMock(side_effect=AssertionError("Monitoring must not poll the meter"))
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert all(item["status"] == "pending" for item in response.data["items"])
        for definition in definitions[:3]:
            runtime._read_one = AsyncMock(return_value=to_native(Data.model_validate(definition["initial_value"])))
            await runtime.read([definition["oad"]], codes=[definition["code"]])
        runtime._read_one = AsyncMock(side_effect=AssertionError("Monitoring must not poll the meter"))
    response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
    items = response.data["items"]
    assert [item["status"] for item in items] == ["normal"] * 3
    assert [item["value"] for item in items] == [50, "184467440737095516.15", False]
    assert items[2]["value"] is False
    assert all(bool(item["sampled_at"]) == (role == "client") for item in items)

    if role == "client":
        runtime._read_one.assert_not_awaited()
        runtime.snapshots["Hz"]["result"] = {"kind": "dar", "dar": 4}
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["status"] == "bad_quality"
        assert response.data["items"][0]["sampled_at"] == items[0]["sampled_at"]
    else:
        runtime.publish("200F0200", Data(type="UInt16", value="5050"))
        response = await snapshots(MonitorSnapshotRequest(ids=ids), request)
        assert response.data["items"][0]["value"] == 50.5
        assert response.data["items"][0]["sampled_at"] is not None

    with storage.begin() as session:
        session.delete(session.get(Dlt698Point, 21))
    assert board.entry_data(board.entries([ids[0]])[0])["available"] is False


def test_existing_monitoring_table_is_migrated_without_replacing_entries(tmp_path):
    path = str(tmp_path / "legacy.db")
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE monitoring_entry (
                id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER,
                yc_id INTEGER, yx_id INTEGER, opcua_id INTEGER, source VARCHAR(12) NOT NULL,
                device_name VARCHAR(64) NOT NULL, point_name VARCHAR(255) NOT NULL,
                point_code VARCHAR(128) NOT NULL, pinned BOOLEAN NOT NULL,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO monitoring_entry (id, source, device_name, point_name, point_code, pinned)
            VALUES (7, 'yc', 'PCS', 'Power', 'P', 1);
        """)
    controller = DbController()
    assert controller.init_sqlite_db(path)
    try:
        controller._migrate_monitoring_schema()
        with sessionmaker(controller.engine)() as session:
            entry = session.get(MonitoringEntry, 7)
            assert entry.pinned and entry.point_code == "P" and entry.dlt698_id is None
        assert any(
            index["unique"] and index["column_names"] == ["dlt698_id"]
            for index in inspect(controller.engine).get_indexes("monitoring_entry")
        )
    finally:
        controller.close_db()
