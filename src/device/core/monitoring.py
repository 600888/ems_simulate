"""Read monitoring snapshots without initiating remote protocol requests."""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from math import isfinite

from src.data.model import Dlt698Point, MonitoringEntry, OpcUaPoint, PointYc, PointYx
from src.data.model.monitoring_entry import MonitoringIec61850Point
from src.data.service.monitoring_iec61850 import model_points, point_key
from src.data.service.monitoring_service import entry_data, source_point
from src.device.protocol.dlt698_handler import Dlt698Handler
from src.device.protocol.dnp3_handler import DNP3ClientHandler
from src.device.protocol.iec104_handler import IEC104ClientHandler
from src.device.protocol.iec61850_handler import IEC61850ServerHandler
from src.device.protocol.opcua_handler import OpcUaClientHandler, OpcUaServerHandler
from src.enums.modbus_def import ProtocolType
from src.enums.point_data import Yc, Yx
from src.log import log
from src.proto.dlt698.point_state import SCALAR_TYPES
from src.proto.dlt698.schema import Data, Operation, OperationItem
from src.proto.opcua.core.values import INTEGER_RANGES, VALUE_TYPES

_CACHED_CLIENT_PROTOCOLS = {
    ProtocolType.ModbusTcpClient,
    ProtocolType.ModbusRtuClient,
    ProtocolType.Dlt645Client,
    ProtocolType.Iec101Client,
    ProtocolType.Iec61850Client,
    ProtocolType.Dnp3Client,
}
_IEC_QUALITY_PROTOCOLS = {ProtocolType.Iec104Server, ProtocolType.Iec101Server, ProtocolType.Iec101Client}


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


def _runtime_point(definition, index, iec61850):
    if isinstance(definition, MonitoringIec61850Point):
        return iec61850.get(definition.point_id)
    point = iec61850.get(point_key(definition.reg_addr, definition.fc)) if iec61850 else None
    return point if point is not None else index.get((definition.frame_type, definition.rtu_addr, definition.code))


async def _write_target(controller, entry: MonitoringEntry):
    definition = source_point(entry)
    if definition is None:
        return None
    device = controller.get_device_by_id(entry.channel_id)
    if device is None or not device.is_protocol_running():
        return None
    handler = device.protocol_handler
    if isinstance(definition, OpcUaPoint):
        if isinstance(handler, OpcUaServerHandler) and handler.server is not None:
            metadata = await handler.server.inspect_node(definition.node_id)
            if metadata.get("value_rank") == -1 and metadata.get("data_type") in VALUE_TYPES:
                return device, definition, definition.node_id, metadata["data_type"]
        elif isinstance(handler, OpcUaClientHandler) and handler.client is not None:
            node = await handler.client.writable_point_node(definition.namespace_uri, definition.node_id)
            if node is not None and node[1] in VALUE_TYPES:
                return device, definition, *node
        return None
    if isinstance(definition, Dlt698Point):
        runtime = handler.runtime if isinstance(handler, Dlt698Handler) else None
        configured = runtime.definitions.get(definition.code) if runtime else None
        if not configured or any(
            configured[key] != definition.definition[key] for key in ("oad", "data_type", "scaler")
        ):
            return None
        if runtime.config.role == "server" or (configured["writable"] and definition.definition["writable"]):
            return device, definition, configured, configured["data_type"]
        return None
    point = _runtime_point(definition, _point_index(device, [(None, definition)]), model_points(device))
    if point is not None and device.point_operator.can_edit_value(point):
        return device, definition, point, "Number"
    return None


async def monitoring_write_type(controller, entry: MonitoringEntry) -> str | None:
    target = await _write_target(controller, entry)
    return target[3] if target else None


def _dlt698_data(configured, value: str | bool) -> Data:
    data_type = configured["data_type"]
    if data_type in SCALAR_TYPES or data_type in ("Int64", "UInt64"):
        with localcontext() as context:
            context.prec = 128
            raw = Decimal(str(value)).scaleb(-configured["scaler"])
            if not raw.is_finite() or abs(raw.adjusted()) > 400:
                raise ValueError("请输入有效数值")
            if data_type.startswith(("Int", "UInt")):
                raw = raw.to_integral_value(rounding=ROUND_HALF_UP)
            value = format(raw, "f")
    return Data(type=data_type, value=value)


async def write_monitoring_value(controller, entry: MonitoringEntry, value: str | bool) -> None:
    target = await _write_target(controller, entry)
    if target is None:
        raise ValueError("当前设备未运行或该测点不可写")
    device, definition, point, data_type = target
    handler = device.protocol_handler
    if isinstance(definition, OpcUaPoint):
        if data_type in INTEGER_RANGES:
            if isinstance(value, bool):
                raise ValueError("请输入整数")
            value = int(value)
        elif data_type in ("Float", "Double"):
            if isinstance(value, bool):
                raise ValueError("请输入数值")
            value = float(value)
        elif data_type == "ByteString":
            value = {"base64": value}
        if isinstance(handler, OpcUaServerHandler):
            await handler.server.write_local_scalar(point, value)
        else:
            await handler.client.write(point, value)
    elif isinstance(definition, Dlt698Point):
        runtime = handler.runtime
        operation = Operation(
            service="local_values" if runtime.config.role == "server" else "set",
            items=[OperationItem(oad=point["oad"], data=_dlt698_data(point, value))],
        )
        result = (await runtime.operate(operation))[0]
        if result["kind"] != "data" and (result["kind"] != "dar" or result["dar"] != 0):
            raise ValueError(result.get("message") or f"DL/T 698 写入失败 (DAR {result.get('dar')})")
    else:
        number = float(value)
        if not isfinite(number):
            raise ValueError("请输入有限数值")
        if (
            isinstance(point, Yx)
            and device.protocol_type not in (ProtocolType.Iec61850Server, ProtocolType.Iec61850Client)
            and number not in (0, 1)
        ):
            raise ValueError("开关量只能写入 0 或 1")
        await device.point_operator.edit_point_value_async(point, number)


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
    quality = point.iec_quality_value if device.protocol_type in _IEC_QUALITY_PROTOCOLS else None
    bad_quality = bool(quality)
    metadata = handler.cached_monitoring_metadata(point) if isinstance(handler, DNP3ClientHandler) else None
    if metadata:
        sampled_at = datetime.fromtimestamp(metadata["received_at"], UTC)
        quality = metadata.get("flags")
        if metadata.get("stale"):
            return _snapshot(entry, "stale", sampled_at=sampled_at, quality=quality)
        bad_quality = metadata.get("valid") is False or bool(metadata.get("quality", {}).get("communication_lost"))
    if point.is_valid is False or bad_quality:
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at, quality=quality)
    if sampled_at is None and device.protocol_type in _CACHED_CLIENT_PROTOCOLS:
        return _snapshot(entry, "pending")
    value = point.real_value if isinstance(point, Yc) else point.value
    if not _primitive(value):
        return _snapshot(entry, "pending", sampled_at=sampled_at, quality=quality)
    return _snapshot(entry, "normal", value, sampled_at, quality)


def _dlt698_value(handler, definition: Dlt698Point, entry: dict, running: bool) -> dict:
    runtime = handler.runtime if isinstance(handler, Dlt698Handler) else None
    if runtime is None:
        return _snapshot(entry, "pending" if running else "offline")

    with runtime.value_lock:
        configured = runtime.definitions.get(definition.code)
        expected = definition.definition
        if configured is None or any(configured[key] != expected[key] for key in ("oad", "data_type", "scaler")):
            return _snapshot(entry, "pending" if running else "offline")
        sample = runtime.snapshots.get(definition.code, {})
        sampled_at = sample.get("last_good_at")
        if not running:
            return _snapshot(entry, "offline", sampled_at=sampled_at)
        result = sample.get("result", {})
        status = result.get("kind")
        if status in ("dar", "validation_error"):
            return _snapshot(
                entry, "bad_quality", sampled_at=sampled_at, quality=result.get("dar", result.get("message"))
            )
        if status == "transport_error":
            return _snapshot(entry, "unavailable", sampled_at=sampled_at, quality=result.get("message"))
        data = sample.get("last_good")
        if data is None and runtime.config.role == "server":
            data = configured["initial_value"]

    if data is None:
        return _snapshot(entry, "pending")
    if data["type"] != expected["data_type"]:
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at)
    value = data["value"]
    if data["type"] in SCALAR_TYPES:
        value = float(Decimal(value).scaleb(expected["scaler"]))
    elif data["type"] in ("Int64", "UInt64"):
        # Leave 64-bit engineering values exact when the browser decodes the snapshot.
        value = format(Decimal(value).scaleb(expected["scaler"]), "f")
    elif data["type"] == "Enum":
        value = int(value)
    if not _primitive(value):
        return _snapshot(entry, "bad_quality", sampled_at=sampled_at)
    return _snapshot(entry, "normal", value, sampled_at)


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
        if isinstance(rows[0][1], Dlt698Point):
            return [_dlt698_value(device.protocol_handler, definition, entry, running) for entry, definition in rows]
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
        iec61850 = model_points(device)
        periodic_points, timeout = _sampling_policy(device) if running else (set(), 0)
        result = []
        for entry, definition in rows:
            point = _runtime_point(definition, index, iec61850)
            if (
                point is None
                and isinstance(definition, MonitoringIec61850Point)
                and getattr(device, "iec61850_model_loaded", False)
            ):
                result.append(_snapshot({**entry, "available": False}, "missing"))
                continue
            if not running:
                handler = device.protocol_handler
                last_sample = point.last_sample_at if point else None
                if point is not None and isinstance(handler, IEC104ClientHandler):
                    sample = handler.received_monitoring_sample(point)
                    last_sample = sample[2] if sample else None
                result.append(_snapshot(entry, "offline", sampled_at=last_sample))
            elif point is None:
                result.append(_snapshot(entry, "pending"))
            elif iec61850 and isinstance(device.protocol_handler, IEC61850ServerHandler):
                value = device.protocol_handler.read_value(point)
                status = "normal" if _primitive(value) else "pending"
                result.append(_snapshot(entry, status, value if status == "normal" else None, point.last_sample_at))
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
