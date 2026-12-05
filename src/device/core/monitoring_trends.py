"""Backend-owned rolling trend samples, shared by every monitoring board view."""

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from src.data.service import monitoring_service as board
from src.device.core.monitoring import read_snapshots
from src.log import log

_SAMPLE_INTERVAL = 2
_RETENTION = timedelta(minutes=30)
_MAX_SAMPLES = int(_RETENTION.total_seconds() / _SAMPLE_INTERVAL) + 1


@dataclass(frozen=True, slots=True)
class _Sample:
    revision: int
    timestamp: datetime
    value: float | int
    break_before: bool


class MonitoringTrendHistory:
    def __init__(self) -> None:
        self._series: dict[int, deque[_Sample]] = {}
        self._gaps: set[int] = set()
        self._epoch = uuid4().hex
        self._revision = 0
        self._membership = 0
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self, controller) -> None:
        self._task = asyncio.create_task(self._run(controller), name="monitoring-trend-sampler")

    async def close(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task

    def discard(self, entry_id: int) -> None:
        self._membership += 1
        self._series.pop(entry_id, None)
        self._gaps.discard(entry_id)

    def clear(self) -> None:
        self._membership += 1
        self._series.clear()
        self._gaps.clear()

    def _prune(self, now: datetime) -> datetime:
        cutoff = now - _RETENTION
        for entry_id, points in list(self._series.items()):
            while points and points[0].timestamp < cutoff:
                points.popleft()
            if not points:
                del self._series[entry_id]
        return cutoff

    def read(self, cursor: str | None) -> dict:
        cutoff = self._prune(datetime.now(UTC))
        scope = f"{self._epoch}.{self._membership}"
        generation, _, revision_text = (cursor or "").partition(":")
        revision = (
            int(revision_text) if generation == scope and revision_text.isascii() and revision_text.isdigit() else -1
        )
        if revision > self._revision:
            revision = -1
        series = {}
        for entry_id, points in self._series.items():
            recent = []
            for point in reversed(points):
                if point.revision <= revision:
                    break
                recent.append({"timestamp": point.timestamp, "value": point.value, "breakBefore": point.break_before})
            if recent:
                series[entry_id] = list(reversed(recent))
        return {
            "cursor": f"{scope}:{self._revision}",
            "reset": revision < 0,
            "cutoff": cutoff,
            "series": series,
        }

    async def collect(self, controller) -> None:
        membership = self._membership
        pinned = await asyncio.to_thread(board.entries, pinned_only=True)
        if membership != self._membership:
            return
        analog = [entry for entry in pinned if board.entry_data(entry)["kind"] == "analog"]
        ids = {entry.id for entry in analog}
        for entry_id in self._series.keys() - ids:
            del self._series[entry_id]
        self._gaps.intersection_update(ids)
        self._prune(datetime.now(UTC))
        if not analog or self._stop.is_set():
            return

        async with asyncio.timeout(5):
            snapshot = await read_snapshots(controller, analog)
        if membership != self._membership:
            return
        self._revision += 1
        timestamp = snapshot["observed_at"]
        for item in snapshot["items"]:
            entry_id, value = item["id"], item["value"]
            if item["status"] != "normal" or type(value) not in (int, float):
                self._gaps.add(entry_id)
                continue
            points = self._series.setdefault(entry_id, deque(maxlen=_MAX_SAMPLES))
            delayed = bool(points and (timestamp - points[-1].timestamp).total_seconds() > 2 * _SAMPLE_INTERVAL)
            points.append(_Sample(self._revision, timestamp, value, delayed or entry_id in self._gaps))
            self._gaps.discard(entry_id)

    async def _run(self, controller) -> None:
        loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            started = loop.time()
            try:
                await self.collect(controller)
            except Exception:
                log.exception("监控中台趋势采样失败")
            delay = max(0.1, _SAMPLE_INTERVAL - (loop.time() - started))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except TimeoutError:
                continue
