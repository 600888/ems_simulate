"""API for the shared point monitoring board."""

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, PositiveInt

from src.data.service import monitoring_service as board
from src.device.core.monitoring import read_snapshots
from src.web.api.exceptions import NotFoundError
from src.web.api.schemas import BaseResponse

monitoring_router = APIRouter(prefix="/api/monitoring", tags=["监控中台"])


class AddMonitorEntries(BaseModel):
    points: list[Annotated[board.PointReference | board.Iec61850PointReference, Field(discriminator="source")]] = Field(
        min_length=1, max_length=2000
    )


class MonitorSnapshotRequest(BaseModel):
    ids: list[PositiveInt] = Field(max_length=2000)


class MonitorEntryUpdate(BaseModel):
    pinned: bool


@monitoring_router.get("/channels/{channel_id}/candidates", response_model=BaseResponse)
async def list_candidates(
    channel_id: PositiveInt,
    search: Annotated[str, Query(max_length=255)] = "",
    kind: Literal["analog", "digital"] | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    *,
    request: Request = None,
):
    controller = request.app.state.device_controller if request is not None else None
    result = await asyncio.to_thread(board.candidates, channel_id, search, kind, offset, limit, controller)
    if result is None:
        raise NotFoundError("设备不存在")
    return BaseResponse(data=result)


@monitoring_router.get("/entries", response_model=BaseResponse)
async def list_entries():
    entries = await asyncio.to_thread(board.entries)
    return BaseResponse(data=[board.entry_data(entry) for entry in entries])


@monitoring_router.delete("/entries", response_model=BaseResponse)
async def clear_entries(request: Request):
    deleted_count = await asyncio.to_thread(board.clear_entries)
    request.app.state.monitoring_trends.clear()
    return BaseResponse(data={"deleted_count": deleted_count})


@monitoring_router.post("/entries/batch", response_model=BaseResponse)
async def add_entries(body: AddMonitorEntries, request: Request = None):
    controller = request.app.state.device_controller if request is not None else None
    return BaseResponse(data=await asyncio.to_thread(board.add_entries, body.points, controller))


@monitoring_router.patch("/entries/{entry_id}", response_model=BaseResponse)
async def set_pinned(entry_id: PositiveInt, body: MonitorEntryUpdate, request: Request):
    if not await asyncio.to_thread(board.set_pinned, entry_id, body.pinned):
        raise NotFoundError("监控点位不存在")
    if not body.pinned:
        request.app.state.monitoring_trends.discard(entry_id)
    return BaseResponse(data=True)


@monitoring_router.delete("/entries/{entry_id}", response_model=BaseResponse)
async def remove_entry(entry_id: PositiveInt, request: Request):
    await asyncio.to_thread(board.remove_entry, entry_id)
    request.app.state.monitoring_trends.discard(entry_id)
    return BaseResponse(data=True)


@monitoring_router.post("/snapshots", response_model=BaseResponse)
async def snapshots(body: MonitorSnapshotRequest, request: Request):
    entries = await asyncio.to_thread(board.entries, body.ids)
    result = await read_snapshots(request.app.state.device_controller, entries)
    return BaseResponse(data=result)


@monitoring_router.get("/trends", response_model=BaseResponse)
async def trends(request: Request, cursor: Annotated[str | None, Query(max_length=80)] = None):
    return BaseResponse(data=request.app.state.monitoring_trends.read(cursor))
