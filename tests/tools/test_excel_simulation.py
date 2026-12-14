"""Excel simulation methods survive persistence and device initialization."""

from contextlib import closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from openpyxl import Workbook, load_workbook
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from src.data.controller.db_controller import DbController
from src.data.model.base import Base
from src.device.core.device import Device
from src.enums.modbus_def import ProtocolType
from src.proto.dlt698.catalog import standard_definition
from src.proto.dlt698.schema import Dlt698Config
from src.tools.excel_point_importer import ExcelPointImporter, create_excel_template
from src.web.api.dlt698.router import import_points
from tests.protocols.dlt698.test_point_management import make_device


@pytest.fixture
def database(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr("src.tools.excel_point_importer.local_session", sessions)
    monkeypatch.setattr("src.data.dao.point_dao.local_session", sessions)
    monkeypatch.setattr("src.data.service.slave_service.SlaveService.get_slave_ids_by_channel", lambda _: [])
    monkeypatch.setattr(Device, "initLog", lambda self: None)
    yield
    engine.dispose()


def load_methods():
    device = Device(ProtocolType.ModbusTcpServer)
    device.importDataPointFromChannel(7)
    return {row["point_code"]: row["simulate_method"] for row in device.getSimulationConfig()}


def test_excel_methods_survive_restart_and_invalid_import_rolls_back(database, tmp_path):
    path = tmp_path / "points.xlsx"
    create_excel_template(str(path))
    wb = load_workbook(path)
    for sheet, method in zip(wb, (" 自增模拟 ", "Pulse", "不模拟", "正弦波"), strict=True):
        assert sheet.cell(1, sheet.max_column).value == "模拟方法"
        assert sheet.data_validations.dataValidation[0].allow_blank
        sheet.append([sheet.title, sheet.title, 1, "0x0010"])
        sheet.cell(2, sheet.max_column, method)
    wb["遥测"].append(["blank", "blank", 1, "0x0012"])
    wb["遥信"].append(["spaces", "spaces", 1, "0x0013"])
    wb["遥信"].cell(3, wb["遥信"].max_column, "  ")
    wb.save(path)
    assert ExcelPointImporter(7).import_from_excel(str(path)) == (2, 2, 1, 1)
    expected = {
        "遥测": "AutoIncrement",
        "遥信": "Pulse",
        "遥控": "None",
        "遥调": "SineWave",
        "blank": "Random",
        "spaces": "Random",
    }
    assert load_methods() == expected
    wb["遥测"]["A2"] = "changed"
    wb["遥调"].cell(2, wb["遥调"].max_column, "不存在")
    wb.save(path)
    wb.close()
    with pytest.raises(ValueError, match="遥调第 2 行.*模拟方法"):
        ExcelPointImporter(7).import_from_excel(str(path))
    assert load_methods() == expected


def test_large_table_method_column_can_precede_legacy_columns(database, tmp_path):
    path = tmp_path / "many.xlsx"
    wb = Workbook()
    wb.active.title = "遥测"
    wb.active.append(
        ["测点编码", "模拟方法", "测点名称", "从机地址", "寄存器地址", "功能码", "解析码", "乘系数", "加系数", "上限值"]
    )
    for index in range(1000):
        wb.active.append(
            [f"P{index}", "斜坡模拟" if index % 2 else None, "功率", 1, hex(index), 3, "INT16_AB", 1, 0, 100]
        )
    wb.save(path)
    wb.close()
    assert ExcelPointImporter(7).import_from_excel(str(path)) == (1000, 0, 0, 0)
    assert load_methods() == {f"P{i}": "Ramp" if i % 2 else "Random" for i in range(1000)}


def test_legacy_sheet_without_column_defaults_to_random(database, tmp_path):
    path = tmp_path / "legacy.xlsx"
    wb = Workbook()
    wb.active.title = "遥测"
    wb.active.append(
        ["测点编码", "测点名称", "从机地址", "寄存器地址", "功能码", "解析码", "乘系数", "加系数", "上限值"]
    )
    wb.active.append(["A", "A", 1, "0x0001", 3, "INT16_AB", 1, 0, 100])
    wb.save(path)
    wb.close()
    ExcelPointImporter(7).import_from_excel(str(path))
    assert load_methods() == {"A": "Random"}


@pytest.mark.parametrize("protocol", ["iec104", "modbus", "dlt645", "dnp3"])
def test_sample_workbooks_import_with_empty_methods(database, protocol):
    path = Path(__file__).parents[2] / "data" / "point_csv" / f"point_sample_{protocol}.xlsx"
    assert sum(ExcelPointImporter(7).import_from_excel(str(path))) > 0
    with closing(load_workbook(path)) as wb:
        for sheet in wb:
            assert "模拟方法" in ExcelPointImporter._header_indices(sheet)


def test_migration_keeps_old_points_and_is_repeatable():
    engine = create_engine("sqlite://")
    controller = DbController()
    controller.db_config = SimpleNamespace(engine=engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE point_yc (code TEXT)"))
        conn.execute(text("INSERT INTO point_yc VALUES ('old')"))
        conn.execute(text("CREATE TABLE opcua_point (point_code TEXT)"))
        conn.execute(text("INSERT INTO opcua_point VALUES ('legacy')"))
    controller._migrate_point_simulation_schema()
    controller._migrate_point_simulation_schema()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT code, simulate_method FROM point_yc")).one() == ("old", "Random")
        assert conn.execute(text("SELECT point_code, simulate_method FROM opcua_point")).one() == ("legacy", "Random")
    engine.dispose()


@pytest.mark.asyncio
async def test_meter_sample_uses_valid_standard_points_and_simulation_methods():
    path = Path(__file__).parents[2] / "data" / "point_csv" / "point_sample_dlt698.xlsx"
    file = SimpleNamespace(filename=path.name, read=AsyncMock(return_value=path.read_bytes()))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with (
        patch("src.web.api.dlt698.router.persist_points", new=AsyncMock()) as save,
        patch("src.web.api.dlt698.router.ChannelService.update_channel"),
    ):
        await import_points(7, request, file)
    config = Dlt698Config(role="server")
    points = [standard_definition(p, config).model_dump(exclude_none=True) for p in save.await_args.args[1]]
    device = make_device(points)
    device.protocol_handler.get_runtime()._make_device()
    assert [r["simulate_method"] for r in device.getSimulationConfig()] == ["SineWave", "Random", "FixedValue", "None"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "header, value, expected", [("模拟方法", "自减", "AutoDecrement"), ("simulate_method", None, "Random")]
)
async def test_dlt698_excel_method_reaches_meter_simulator(header, value, expected):
    wb = Workbook()
    wb.active.append(["code", "name", "oad", "data_type", "initial_value", header])
    wb.active.append(["freq", "频率", "200F0200", "UInt16", '{"type":"UInt16","value":"5000"}', value])
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    file = SimpleNamespace(filename="meter.xlsx", read=AsyncMock(return_value=stream.getvalue()))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with (
        patch("src.web.api.dlt698.router.persist_points", new=AsyncMock()) as save,
        patch("src.web.api.dlt698.router.ChannelService.update_channel"),
    ):
        await import_points(7, request, file)
    point = save.await_args.args[1][0]
    device = make_device([point.model_dump(exclude_none=True)])
    assert device.getSimulationConfig()[0]["simulate_method"] == expected
