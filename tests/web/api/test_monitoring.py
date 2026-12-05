from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, update
from sqlalchemy.orm import sessionmaker

from src.data.controller.db_controller import DbController
from src.data.model import Channel, OpcUaPoint, PointYc, PointYx
from src.data.service import monitoring_service as board
from src.device.auto_read.models import AutoReadConfig
from src.device.core.point.point_manager import PointManager
from src.device.protocol.iec104_handler import IEC104ClientHandler
from src.device.protocol.opcua_handler import OpcUaClientHandler
from src.enums.modbus_def import ProtocolType
from src.enums.point_data import Yc, Yx
from src.web.api.monitoring import AddMonitorEntries, MonitorSnapshotRequest, add_entries, list_candidates, snapshots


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
