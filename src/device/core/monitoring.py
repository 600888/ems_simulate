"""Read monitoring snapshots without initiating remote protocol requests."""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from math import isfinite

from src.data.model import MonitoringEntry, OpcUaPoint, PointYc, PointYx
from src.data.service.monitoring_service import entry_data, source_point
from src.device.protocol.iec104_handler import IEC104ClientHandler
from src.device.protocol.opcua_handler import OpcUaClientHandler, OpcUaServerHandler
from src.enums.modbus_def import ProtocolType
from src.enums.point_data import Yc
from src.log import log


def _snapshot(entry, status, value=None, sampled_at=None, quality=None) -> dict:
    return {**entry, "status": status, "value": value, "sampled_at": sampled_at, "quality": quality}


def _primitive(value) -> bool:
    return isinstance(value, (str, bool, int)) or isinstance(value, float) and isfinite(value)


def _iec104_value(handler: IEC104ClientHandler, point, entry: dict) -> dict:
    sample = handler.received_monitoring_sample(point)
    if sample is None:
        return _snapshot(entry, "pending")
    raw, quality, sampled_at = sample
    if quality:
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at, quality=quality)
    value = round(raw * point.mul_coe + point.add_coe, 3) if isinstance(point, Yc) else raw
    if not _primitive(value):
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at, quality=quality)
    return _snapshot(entry, "normal", value, sampled_at, quality)


def _point_index(device, rows) -> dict:
    manager = device.point_manager
    sources = {
        (definition.frame_type, definition.rtu_addr)
        for _, definition in rows
        if isinstance(definition, (PointYc, PointYx))
    }
    return {
        (frame_type, station, point.code): point
        for frame_type, station in sources
        for point in (manager.yc_dict if frame_type == 0 else manager.yx_dict).get(station, ())
        if getattr(point, "scalar", True)
    }


def _sampling_policy(device) -> tuple[set, float]:
    if device.protocol_type not in (ProtocolType.ModbusTcpClient, ProtocolType.ModbusRtuClient):
        return set(), 0
    config = device.auto_read_manager.current_config()
    if config is None or not device.auto_read_manager.is_running():
        return set(), 0
    points = device._select_auto_read_points(config)
    # Allow for a serialized cycle whose individual requests take longer than its target interval.
    request_spacing = len(points) * config.request_interval_ms
    return set(points), max(6000, 3 * config.cycle_interval_ms, 6000 + request_spacing) / 1000


def _generic_value(device, point, entry, observed_at, periodic_points, timeout) -> dict:
    handler = device.protocol_handler
    if isinstance(handler, IEC104ClientHandler):
        return _iec104_value(handler, point, entry)
    sampled_at = point.last_sample_at
    if point in periodic_points and sampled_at and (observed_at - sampled_at).total_seconds() > timeout:
        return _snapshot(entry, "stale", sampled_at=sampled_at)
    quality = point.iec_quality_value if device.protocol_type is ProtocolType.Iec104Server else None
    if point.is_valid is False or quality:
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at, quality=quality)
    if sampled_at is None and device.protocol_type in (ProtocolType.ModbusTcpClient, ProtocolType.ModbusRtuClient):
        return _snapshot(entry, "pending")
    value = point.real_value if isinstance(point, Yc) else point.value
    if not _primitive(value):
        return _snapshot(entry, "pending", sampled_at=sampled_at, quality=quality)
    return _snapshot(entry, "normal", value, sampled_at, quality)


async def _opcua_value(handler, definition: OpcUaPoint, entry: dict, read_slots: asyncio.Semaphore) -> dict:
    if isinstance(handler, OpcUaServerHandler) and handler.server is not None:
        async with read_slots:
            try:
                sample = await asyncio.wait_for(handler.server.read(definition.node_id), 2)
            except TimeoutError:
                return _snapshot(entry, "stale")
            except Exception:
                return _snapshot(entry, "unavailable")
    elif isinstance(handler, OpcUaClientHandler) and handler.client is not None:
        sample = handler.client.cached_point_sample(definition.namespace_uri, definition.node_id)
    else:
        return _snapshot(entry, "unavailable")
    if sample is None:
        return _snapshot(entry, "pending")
    quality = sample["status_code"]
    if not quality.startswith("Good"):
        return _snapshot(entry, "bad_quality", sampled_at=sample.get("last_good"), quality=quality)
    sampled_at = sample.get("source_timestamp") or sample.get("server_timestamp") or sample.get("last_good")
    value = sample["value"]
    if isinstance(value, dict) and value.keys() == {"integer"}:
        value = value["integer"]
    if not _primitive(value):
        return _snapshot(entry, "pending", sampled_at=sampled_at, quality=quality)
    return _snapshot(entry, "normal", value, sampled_at, quality)


async def _read_channel(controller, channel_id, rows, observed_at, read_slots) -> list[dict]:
    try:
        device = controller.get_device_by_id(channel_id)
        if device is None:
            return [_snapshot(entry, "offline") for entry, _ in rows]
        running = device.is_protocol_running()
        if isinstance(rows[0][1], OpcUaPoint):
            if not running:
                return [_snapshot(entry, "offline") for entry, _ in rows]
            return list(
                await asyncio.gather(
                    *(
                        _opcua_value(device.protocol_handler, definition, entry, read_slots)
                        for entry, definition in rows
                    )
                )
            )

        index = _point_index(device, rows)
        periodic_points, timeout = _sampling_policy(device) if running else (set(), 0)
        result = []
        for entry, definition in rows:
            point = index.get((definition.frame_type, definition.rtu_addr, definition.code))
            if not running:
                handler = device.protocol_handler
                last_sample = point.last_sample_at if point else None
                if point is not None and isinstance(handler, IEC104ClientHandler):
                    sample = handler.received_monitoring_sample(point)
                    last_sample = sample[2] if sample else None
                result.append(_snapshot(entry, "offline", sampled_at=last_sample))
            elif point is None:
                result.append(_snapshot(entry, "pending"))
            else:
                result.append(_generic_value(device, point, entry, observed_at, periodic_points, timeout))
        return result
    except Exception:
        log.exception("监控中台读取通道 %s 失败", channel_id)
        return [_snapshot(entry, "unavailable") for entry, _ in rows]


async def read_snapshots(controller, monitored: list[MonitoringEntry]) -> dict:
    observed_at = datetime.now(UTC)
    by_channel = defaultdict(list)
    results = {}
    for item in monitored:
        entry = entry_data(item)
        point = source_point(item)
        if point is None:
            results[item.id] = _snapshot(entry, "missing")
        else:
            by_channel[item.channel_id].append((entry, point))

    read_slots = asyncio.Semaphore(8)
    groups = await asyncio.gather(
        *(_read_channel(controller, channel, rows, observed_at, read_slots) for channel, rows in by_channel.items())
    )
    for group in groups:
        results.update((row["id"], row) for row in group)
    return {"observed_at": observed_at, "items": [results[item.id] for item in monitored]}
