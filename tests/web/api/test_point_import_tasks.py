import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

from openpyxl import Workbook
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from src.data.model.base import Base
from src.data.model.point_yc import PointYc
from src.tools import excel_point_importer
from src.web.api.channel import import_points as routes
from src.web.api.exceptions import ConflictError
from src.web.point_import_tasks import PointImportTaskManager


@pytest.mark.asyncio
async def test_import_progress_can_be_polled_while_workbook_is_still_processing(monkeypatch, tmp_path):
    waiting, release = threading.Event(), threading.Event()

    class SlowImporter:
        def __init__(self, channel_id):
            assert channel_id == 7

        def import_from_excel(self, path, *, on_rows):
            assert path.endswith("points.xlsx")
            on_rows(100, 200)
            waiting.set()
            if not release.wait(5):
                raise RuntimeError("test did not release workbook importer")
            return 200, 0, 0, 0

    monkeypatch.setattr(routes, "ExcelPointImporter", SlowImporter)
    monkeypatch.setattr(routes, "require_tabular_point_channel", lambda _id: {"protocol_type": 1})
    monkeypatch.setattr(routes, "get_storage_path", lambda _name: str(tmp_path))
    sync = AsyncMock()
    monkeypatch.setattr(routes, "_sync_imported_points", sync)
    manager = PointImportTaskManager()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(point_import_tasks=manager)))
    file = SimpleNamespace(filename="points.xlsx", read=AsyncMock(return_value=b"excel"))

    try:
        submitted = await asyncio.wait_for(routes.import_points(request, 7, file, True), 2)
        task_id = submitted.data["id"]
        assert submitted.data["status"] == "running"
        assert await asyncio.to_thread(waiting.wait, 3)
        snapshot = (await routes.get_point_import_task(task_id, request)).data
        assert snapshot["stage"] == "processing"
        assert (snapshot["rows_completed"], snapshot["rows_total"], snapshot["progress"]) == (100, 200, 45)
        with pytest.raises(ConflictError, match="已有点表导入任务"):
            await routes.import_points(request, 7, file)
    finally:
        release.set()
        await manager.close()

    finished = (await routes.get_point_import_task(task_id, request)).data
    assert (finished["status"], finished["progress"], finished["result"]["total"]) == ("completed", 100, 200)
    sync.assert_awaited_once_with(request, 7)
    assert list(tmp_path.iterdir()) == []


def test_excel_import_rolls_back_all_sheets_when_a_later_sheet_is_invalid(monkeypatch, tmp_path):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(excel_point_importer, "local_session", sessions)
    with sessions() as session, session.begin():
        session.add(PointYc(channel_id=7, code="old", name="Old point", reg_addr="0x0000", max_limit=100, min_limit=0))

    path = tmp_path / "points.xlsx"
    workbook = Workbook()
    telemetry = workbook.active
    telemetry.title = "遥测"
    signal = workbook.create_sheet("遥信")
    telemetry.append(["编码", "名称", "从机", "地址", "功能码", "解析码", "乘系数", "加系数", "上限", "下限"])
    telemetry.append(["new", "New point", 1, "0x0001", 3, "UINT16_AB", 1, 0, 100, 0])
    signal.append(["编码", "名称", "从机", "地址", "功能码", "解析码", "位偏移"])
    signal.append(["invalid", "Invalid point", 1, "0x0002", "invalid function", "UINT16_AB", 1])
    workbook.save(path)
    workbook.close()

    try:
        with pytest.raises(ValueError, match="invalid function"):
            excel_point_importer.ExcelPointImporter(7).import_from_excel(str(path))
        with sessions() as session:
            assert session.scalars(select(PointYc.code).where(PointYc.channel_id == 7)).all() == ["old"]
    finally:
        engine.dispose()
