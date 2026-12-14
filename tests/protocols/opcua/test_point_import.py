"""OPC UA workbook validation and transactional point import."""

import asyncio
from io import BytesIO
from pathlib import Path
import random
import socket

from asyncua import ua
from openpyxl import load_workbook
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from src.data.model.channel import Channel
from src.data.model.opcua_config import OpcUaConfig
from src.data.model.opcua_feature import OpcUaFeature
from src.data.model.opcua_node import OpcUaNode
from src.data.model.opcua_point import OpcUaPoint
import src.data.service.opcua_point_import as import_module
from src.proto.opcua.core.feature_config import Rule, SimulationConfig
from src.proto.opcua.core.transport import UaClientCore, UaServerCore
from src.proto.opcua.plugins.simulation import rule_value
from src.proto.opcua.point_excel import export_point_excel, parse_point_excel
from src.proto.opcua.server import OpcUaServer

TEMPLATE = Path(__file__).parents[3] / "data/point_csv/point_sample_opcua.xlsx"


@pytest.fixture
def isolated_db(monkeypatch):
    engine = create_engine("sqlite://")
    Channel.metadata.create_all(
        engine,
        tables=[
            Channel.__table__,
            OpcUaConfig.__table__,
            OpcUaFeature.__table__,
            OpcUaNode.__table__,
            OpcUaPoint.__table__,
        ],
    )
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(import_module, "local_session", sessions)
    with sessions() as session, session.begin():
        session.add_all(
            [
                Channel(
                    id=1, code="UA_CLIENT", name="UA client", protocol_type=7, conn_type=1, ip="127.0.0.1", port=4840
                ),
                Channel(
                    id=2, code="UA_SERVER", name="UA server", protocol_type=7, conn_type=2, ip="127.0.0.1", port=4841
                ),
            ]
        )
    yield sessions
    engine.dispose()


def edited_workbook(sheet_name: str, cell: str, value) -> bytes:
    workbook = load_workbook(TEMPLATE)
    if value == "__DUPLICATE_FIRST__":
        value = workbook[sheet_name]["A2"].value
    workbook[sheet_name][cell] = value
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


def test_template_preview_and_server_import(isolated_db):
    content = TEMPLATE.read_bytes()
    inspection = import_module.OpcUaPointImportService.preview(2, content)
    assert inspection.to_dict()["counts"] == {"遥测": 13, "遥信": 7, "遥控": 3, "遥调": 4}
    assert not inspection.errors and not inspection.conflicts

    result = import_module.OpcUaPointImportService.apply(2, content, inspection.parsed.sha256, "add")
    assert result["created"] == 27 and result["updated"] == 0
    with isolated_db() as session:
        assert session.scalar(select(func.count()).select_from(OpcUaPoint)) == 27
        assert session.scalar(select(func.count()).select_from(OpcUaNode)) == 27
        assert session.get(OpcUaConfig, 2).namespace_uri == "urn:ems:simulate:bess"
        rules = SimulationConfig.model_validate(session.get(OpcUaFeature, (2, "simulation")).config).rules
        assert len(rules) == 27 and all(rule.kind == "random" for rule in rules)
    listed = import_module.OpcUaPointImportService.list_points(2, point_type=0, limit=5)
    assert listed["total"] == 13 and len(listed["points"]) == 5
    assert import_module.OpcUaPointImportService.has_points(2)
    exported = parse_point_excel(import_module.OpcUaPointImportService.export(2))
    assert not exported.errors and len(exported.rows) == 27
    actual = {
        row["point_code"]: {key: value for key, value in row.items() if key != "excel_row"} for row in exported.rows
    }
    expected = {
        row["point_code"]: {key: value for key, value in row.items() if key != "excel_row"}
        for row in inspection.parsed.rows
    }
    assert actual == expected


@pytest.mark.parametrize("channel_id", [1, 2])
def test_clear_points_preserves_standalone_nodes(isolated_db, channel_id):
    content = TEMPLATE.read_bytes()
    service = import_module.OpcUaPointImportService
    digest = service.preview(channel_id, content).parsed.sha256
    service.apply(channel_id, content, digest, "add")
    with isolated_db() as session, session.begin():
        session.add(
            OpcUaNode(
                channel_id=channel_id,
                node_id="ns=2;s=standalone",
                namespace_uri="urn:ems:simulate:bess",
                browse_name="Standalone",
                data_type="Double",
                initial_value=0.0,
                writable=False,
            )
        )
    assert service.clear(channel_id) == {"deleted": 27}
    assert not service.has_points(channel_id)
    with isolated_db() as session:
        assert session.scalars(select(OpcUaNode.node_id)).all() == ["ns=2;s=standalone"]
    assert service.clear(channel_id) == {"deleted": 0}


def test_client_import_only_creates_local_points(isolated_db):
    content = edited_workbook("遥信", "J2", "脉冲模拟")
    digest = import_module.OpcUaPointImportService.preview(1, content).parsed.sha256
    result = import_module.OpcUaPointImportService.apply(1, content, digest, "add")
    assert result["role"] == "client" and result["created"] == 27
    with isolated_db() as session:
        assert session.scalar(select(func.count()).select_from(OpcUaPoint)) == 27
        assert session.scalar(select(func.count()).select_from(OpcUaNode)) == 0
        assert session.scalar(select(func.count()).select_from(OpcUaFeature)) == 0
    exported = parse_point_excel(import_module.OpcUaPointImportService.export(1))
    assert next(row for row in exported.rows if row["point_code"] == "PCS_RUN")["simulate_method"] == "Pulse"


@pytest.mark.parametrize(
    "sheet,cell,value,field",
    [
        ("遥测", "A3", "__DUPLICATE_FIRST__", "测点编码"),
        ("遥测", "D2", "bad-node-id", "NodeId"),
        ("遥控", "J2", "MISSING_SIGNAL", "关联遥信编码"),
        ("遥测", "N2", "不存在的方法", "模拟方法"),
        ("遥信", "J2", "自增模拟", "模拟方法"),
        ("遥控", "K2", "SineWave", "模拟方法"),
    ],
)
def test_row_errors_prevent_any_write(isolated_db, sheet, cell, value, field):
    content = edited_workbook(sheet, cell, value)
    inspection = import_module.OpcUaPointImportService.preview(2, content)
    assert any(error.field == field for error in inspection.errors)
    with pytest.raises(import_module.PointImportError) as error:
        import_module.OpcUaPointImportService.apply(2, content, inspection.parsed.sha256, "add")
    assert any(item.field == field for item in error.value.errors)
    with isolated_db() as session:
        assert session.scalar(select(func.count()).select_from(OpcUaPoint)) == 0
        assert session.scalar(select(func.count()).select_from(OpcUaNode)) == 0
        assert session.scalar(select(func.count()).select_from(OpcUaFeature)) == 0


def test_methods_and_legacy_sheets_round_trip(isolated_db):
    workbook = load_workbook(TEMPLATE)
    workbook["遥测"]["N1"] = "simulate_method"
    for index, method in enumerate(["定值", "自增模拟", "AutoDecrement", "正弦波", "Ramp", "脉冲", "不模拟", "  "], 2):
        workbook["遥测"][f"N{index}"] = method
    workbook["遥测"]["G2"] = 10
    workbook["遥信"]["J2"] = "Pulse"
    workbook["遥控"]["K2"] = "FixedValue"
    workbook["遥调"].delete_cols(15)
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    service = import_module.OpcUaPointImportService
    content = stream.getvalue()
    parsed = service.preview(2, content).parsed
    service.apply(2, content, parsed.sha256, "add")
    with isolated_db() as session:
        rules = {rule["node_id"]: Rule(**rule) for rule in session.get(OpcUaFeature, (2, "simulation")).config["rules"]}
    assert len(rules) == 26
    numeric = [rules.get(row["node_id"]) for row in parsed.rows[:8]]
    assert [r.kind if r else None for r in numeric] == [
        "fixed",
        "step",
        "step",
        "sine",
        "ramp",
        "pulse",
        None,
        "random",
    ]
    assert numeric[0].value == 750 and numeric[0].interval_ms == 50
    assert numeric[1].step == 1 and numeric[2].step == -1
    assert numeric[1].minimum == -1000 and numeric[1].maximum == 1000
    assert all(rules[row["node_id"]].kind == "random" for row in parsed.rows if row["sheet"] == "遥调")
    exported = parse_point_excel(service.export(2))
    assert not exported.errors
    assert {r["node_id"]: r["simulate_method"] for r in exported.rows} == {
        r["node_id"]: r["simulate_method"] for r in parsed.rows
    }


def test_overwrite_and_delete_only_affect_imported_nodes(isolated_db):
    service = import_module.OpcUaPointImportService
    content = TEMPLATE.read_bytes()
    parsed = service.preview(2, content).parsed
    service.apply(2, content, parsed.sha256, "add")
    first = parsed.rows[0]
    standalone = Rule(node_id="ns=2;s=standalone", kind="sine").model_dump()
    with isolated_db() as session, session.begin():
        feature = session.get(OpcUaFeature, (2, "simulation"))
        rules = feature.config["rules"]
        feature.config = {"rules": [{**rules[0], "kind": "sine", "write_policy": "reject"}, *rules[1:], standalone]}
    exported = parse_point_excel(service.export(2))
    assert next(r for r in exported.rows if r["node_id"] == first["node_id"])["simulate_method"] == "SineWave"
    listed = service.list_points(2, search=first["point_code"])
    assert listed["points"][0]["simulate_method"] == "SineWave"
    service.apply(2, content, parsed.sha256, "overwrite")
    with isolated_db() as session:
        rules = session.get(OpcUaFeature, (2, "simulation")).config["rules"]
        current = next(rule for rule in rules if rule["node_id"] == first["node_id"])
        assert current["kind"] == "random" and current["write_policy"] == "reject"
    for cell, value in [("N2", "不模拟"), ("N2", "随机"), ("D2", "ns=2;s=moved")]:
        content = edited_workbook("遥测", cell, value)
        service.apply(2, content, service.preview(2, content).parsed.sha256, "overwrite")
        with isolated_db() as session:
            rules = session.get(OpcUaFeature, (2, "simulation")).config["rules"]
            assert (first["node_id"] in {r["node_id"] for r in rules}) == (value == "随机")
            assert standalone in rules
    assert service.delete_point(2, first["point_code"])
    with isolated_db() as session:
        rules = session.get(OpcUaFeature, (2, "simulation")).config["rules"]
        assert all(rule["node_id"] != "ns=2;s=moved" for rule in rules)
    service.clear(2)
    with isolated_db() as session:
        assert session.get(OpcUaFeature, (2, "simulation")).config["rules"] == [standalone]


def test_bulk_import_exceeds_previous_rule_limit(isolated_db):
    sample = parse_point_excel(TEMPLATE.read_bytes()).rows[0]
    content = export_point_excel([{**sample, "point_code": f"p{i}", "node_id": f"ns=2;s=p{i}"} for i in range(1001)])
    service = import_module.OpcUaPointImportService
    preview = service.preview(2, content)
    assert not preview.errors
    service.apply(2, content, preview.parsed.sha256, "add")
    with isolated_db() as session:
        rules = SimulationConfig.model_validate(session.get(OpcUaFeature, (2, "simulation")).config).rules
        assert len(rules) == 1001


def test_boolean_and_numeric_waveforms():
    rng = random.Random(1)
    rule = Rule(node_id="ns=2;s=test", kind="random", minimum=2, maximum=4, period_s=4, interval_ms=1000)
    flags = [rule_value(rule, t, "Boolean", rng) for t in range(32)]
    assert all(isinstance(flag, bool) for flag in flags) and set(flags) == {True, False}
    rule.kind = "pulse"
    assert [rule_value(rule, t, "Boolean", rng) for t in (0, 2, 4)] == [True, False, True]
    assert [rule_value(rule, t, "Int32", rng) for t in (0, 2, 4)] == [4, 2, 4]
    rule.kind = "ramp"
    assert [rule_value(rule, t, "Double", rng) for t in (0, 1, 2, 4)] == [2, 2.5, 3, 2]
    rule.kind, rule.step = "step", -1
    assert [rule_value(rule, t, "Int32", rng) for t in range(4)] == [4, 3, 2, 4]


def test_add_conflict_then_explicit_overwrite(isolated_db):
    content = TEMPLATE.read_bytes()
    digest = import_module.OpcUaPointImportService.preview(2, content).parsed.sha256
    import_module.OpcUaPointImportService.apply(2, content, digest, "add")
    inspection = import_module.OpcUaPointImportService.preview(2, content)
    assert len(inspection.conflicts) == 27
    with pytest.raises(import_module.PointImportError, match="冲突"):
        import_module.OpcUaPointImportService.apply(2, content, digest, "add")
    result = import_module.OpcUaPointImportService.apply(2, content, digest, "overwrite")
    assert result["created"] == 0 and result["updated"] == 27
    with isolated_db() as session:
        assert session.scalar(select(func.count()).select_from(OpcUaPoint)) == 27


def test_file_digest_must_match_preview(isolated_db):
    with pytest.raises(import_module.PointImportError, match="重新预检"):
        import_module.OpcUaPointImportService.apply(2, TEMPLATE.read_bytes(), "wrong", "add")
    with isolated_db() as session:
        assert session.scalar(select(func.count()).select_from(OpcUaPoint)) == 0


@pytest.mark.asyncio
async def test_imported_server_nodes_can_be_browsed_and_written(isolated_db):
    content = TEMPLATE.read_bytes()
    digest = import_module.OpcUaPointImportService.preview(2, content).parsed.sha256
    import_module.OpcUaPointImportService.apply(2, content, digest, "add")
    with isolated_db() as session:
        definitions = [
            {
                "node_id": row.node_id,
                "browse_name": row.browse_name,
                "data_type": row.data_type,
                "initial_value": row.initial_value,
                "writable": row.writable,
            }
            for row in session.scalars(select(OpcUaNode)).all()
        ]
        control_id = session.scalar(select(OpcUaPoint.node_id).where(OpcUaPoint.point_type == 2).limit(1))
        telemetry_id = session.scalar(select(OpcUaPoint.node_id).where(OpcUaPoint.point_type == 0).limit(1))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with isolated_db() as session:
        features = {"simulation": session.get(OpcUaFeature, (2, "simulation")).config}
    server = OpcUaServer("127.0.0.1", port, "urn:ems:simulate:bess")
    client = UaClientCore(server.endpoint_url)
    try:
        await server.start()
        await server.configure_definitions(definitions, features)
        async with asyncio.timeout(5):
            while len(server.stream.page()["events"]) < 27:
                await asyncio.sleep(0.02)
        simulated = {event["node_id"]: event["value"] for event in server.stream.page()["events"]}
        assert len(simulated) == 27 and isinstance(simulated[control_id], bool)
        await client.start()
        nodes = await client.browse(limit=100)
        assert len([item for item in nodes if item["node_id"].startswith("ns=2;s=")]) == 27
        assert any(item["node_id"] == control_id for item in nodes)
        assert (await client.write(control_id, True))["value"] is True
        with pytest.raises(ua.UaStatusCodeError):
            await client.write(telemetry_id, 1.0)
    finally:
        await client.stop()
        await server.stop()
