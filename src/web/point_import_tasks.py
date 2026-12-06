"""Point import work owned by the application, with pollable progress."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from time import monotonic
from typing import Protocol
from uuid import uuid4

from fastapi import Request

from src.web.api.exceptions import ConflictError, NotFoundError
from src.web.api.schemas import BaseResponse
from src.web.log import log


class ImportProgress(Protocol):
    def __call__(
        self, stage: str, percentage: int, completed: int | None = None, total: int | None = None, /
    ) -> None: ...


ImportOperation = Callable[[ImportProgress], Awaitable[BaseResponse]]


@dataclass
class PointImportTask:
    id: str
    channel_id: int
    status: str = "running"
    progress: dict = field(default_factory=lambda: {"stage": "pending", "progress": 0})
    result: dict | None = None
    error: str | None = None
    finished_at: float | None = None
    task: asyncio.Task | None = None

    def update(self, stage: str, percentage: int, completed: int | None = None, total: int | None = None) -> None:
        # A workbook worker can publish a whole snapshot from its thread.
        self.progress = {"stage": stage, "progress": percentage, "rows_completed": completed, "rows_total": total}

    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "channel_id": self.channel_id,
            "status": self.status,
            "rows_completed": None,
            "rows_total": None,
            **self.progress,
            "result": self.result,
            "error": self.error,
        }


class PointImportTaskManager:
    def __init__(self):
        self.tasks: dict[str, PointImportTask] = {}
        self.active_channels: set[int] = set()
        self.closing = False

    def reserve(self, channel_id: int) -> None:
        if self.closing:
            raise ConflictError("服务正在关闭，无法开始导入点表")
        if channel_id in self.active_channels:
            raise ConflictError("该设备已有点表导入任务正在运行，请等待完成")
        self.active_channels.add(channel_id)

    async def submit(self, channel_id: int, operation: ImportOperation, *, background: bool) -> BaseResponse:
        self.reserve(channel_id)
        if not background:
            try:
                return await operation(ignore_progress)
            finally:
                self.active_channels.remove(channel_id)

        finished = sorted(
            (job for job in self.tasks.values() if job.finished_at is not None),
            key=lambda job: job.finished_at or 0,
        )
        cutoff = monotonic() - 3600
        for index, job in enumerate(finished):
            if index < len(finished) - 31 or (job.finished_at or 0) < cutoff:
                del self.tasks[job.id]
        job = PointImportTask(uuid4().hex, channel_id)
        self.tasks[job.id] = job
        job.task = asyncio.create_task(self._run(job, operation), name=f"point-import-{job.id}")
        return BaseResponse(data=job.snapshot())

    async def _run(self, job: PointImportTask, operation: ImportOperation) -> None:
        try:
            response = await operation(job.update)
            job.result = response.data
            job.update("completed", 100)
            job.status = "completed"
        except Exception as exc:
            log.exception(f"设备 {job.channel_id} 的点表导入任务失败")
            job.error = str(exc) or type(exc).__name__
            job.status = "failed"
        finally:
            job.finished_at = monotonic()
            self.active_channels.remove(job.channel_id)

    def get(self, task_id: str) -> PointImportTask:
        job = self.tasks.get(task_id)
        if job is None:
            raise NotFoundError("点表导入任务不存在或已过期")
        return job

    async def close(self) -> None:
        self.closing = True
        await asyncio.gather(*(asyncio.shield(job.task) for job in self.tasks.values() if job.task))


def ignore_progress(_stage: str, _percentage: int, _completed: int | None = None, _total: int | None = None) -> None:
    pass


async def submit_point_import(
    request: Request, channel_id: int, operation: ImportOperation, *, background: bool
) -> BaseResponse:
    manager = getattr(request.app.state, "point_import_tasks", None)
    if manager is None:
        if not background:
            return await operation(ignore_progress)
        manager = request.app.state.point_import_tasks = PointImportTaskManager()
    return await manager.submit(channel_id, operation, background=background)
