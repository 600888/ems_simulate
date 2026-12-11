"""API for the shared point monitoring board."""

import asyncio
from decimal import DecimalException
from typing import Annotated, Literal

from asyncua import ua
from dlt698.errors import Dlt698Error
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, PositiveInt, StrictBool, StringConstraints

from src.data.service import monitoring_service as board
from src.device.core.monitoring import monitoring_write_type, read_snapshots, write_monitoring_value
from src.web.api.exceptions import NotFoundError, OperationError, ValidationError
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


class MonitorValueUpdate(BaseModel):
    value: Annotated[str, StringConstraints(strict=True, max_length=87384)] | StrictBool


async def _get_entry(entry_id: int):
    entries = await asyncio.to_thread(board.entries, [entry_id])
    if not entries:
        raise NotFoundError("监控点位不存在")
    return entries[0]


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


@monitoring_router.get("/entries/{entry_id}/details", response_model=BaseResponse)
async def entry_details(entry_id: PositiveInt, request: Request):
    entry = await _get_entry(entry_id)
    mappings = await asyncio.to_thread(board.entry_mappings, entry)
    write_type, write_error = None, None
    try:
        write_type = await monitoring_write_type(request.app.state.device_controller, entry)
    except (ValueError, RuntimeError, OSError, ua.UaError) as exc:
        write_error = str(exc) or type(exc).__name__
    return BaseResponse(data={"mappings": mappings, "write_type": write_type, "write_error": write_error})


@monitoring_router.put("/entries/{entry_id}/value", response_model=BaseResponse)
async def set_entry_value(entry_id: PositiveInt, body: MonitorValueUpdate, request: Request):
    entry = await _get_entry(entry_id)
    try:
        await write_monitoring_value(request.app.state.device_controller, entry, body.value)
    except DecimalException as exc:
        raise ValidationError("请输入有效数值") from exc
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    except (RuntimeError, OSError, ua.UaError, Dlt698Error) as exc:
        raise OperationError(str(exc) or "测点写入失败") from exc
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
