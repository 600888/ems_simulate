"""Storage and point-directory queries for the shared monitoring board."""

from collections import defaultdict
from dataclasses import dataclass, field
import json
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from src.data.controller.db import local_session
from src.data.model import Channel, Dlt698Point, MonitoringEntry, OpcUaPoint, PointYc, PointYx
from src.data.model.monitoring_entry import MonitoringIec61850Point
from src.data.service.monitoring_iec61850 import model_points, point_key
from src.data.service.point_mapping_service import PointMappingService
from src.data.service.point_protocol_filter import looks_like_iec61850

Source = Literal["yc", "yx", "opcua", "dlt698"]
PointDefinition = PointYc | PointYx | OpcUaPoint | Dlt698Point
MODELS = {"yc": PointYc, "yx": PointYx, "opcua": OpcUaPoint, "dlt698": Dlt698Point}
# Protocol IDs 0–6 share the legacy telemetry and indication tables.
SOURCES_BY_PROTOCOL = {**dict.fromkeys(range(7), ("yc", "yx")), 7: ("opcua",), 8: ("dlt698",)}


@dataclass(frozen=True, slots=True)
class PointReference:
    channel_id: int
    source: Source
    point_id: int
    pinned: bool = field(default=False, compare=False)


@dataclass(frozen=True, slots=True)
class Iec61850PointReference:
    channel_id: int
    source: Literal["iec61850"]
    point_id: str
    pinned: bool = field(default=False, compare=False)


def _model_point_data(point, key: str) -> dict:
    return {
        "name": point.name,
        "code": point.code,
        "kind": "analog" if key.startswith("MX:") else "digital",
        "unit": None,
    }


def _model_catalog(controller, channel_id: int) -> dict:
    return model_points(controller.get_device_by_id(channel_id)) if controller is not None else {}


def _existing_model_entries(session: Session, channel_ids: list[int]) -> dict:
    existing = {}
    for entry in session.scalars(
        select(MonitoringEntry).where(
            MonitoringEntry.channel_id.in_(channel_ids), MonitoringEntry.source.in_(("iec61850", "yc", "yx"))
        )
    ):
        source = getattr(entry, entry.source)
        if isinstance(source, MonitoringIec61850Point):
            key = source.point_id
        elif source is not None and _monitorable(source, 4):
            key = point_key(source.reg_addr, source.fc)
        else:
            key = None
        if key is not None:
            existing[entry.channel_id, key] = entry.id
    return existing


def _point_data(point: PointDefinition) -> dict:
    if isinstance(point, Dlt698Point):
        definition = point.definition
        kind = "digital" if definition["data_type"] in ("Boolean", "Enum", "BitString") else "analog"
        return {"name": definition["name"], "code": point.code, "kind": kind, "unit": definition.get("unit") or None}
    if isinstance(point, OpcUaPoint):
        kind = "digital" if point.point_type == 1 else "analog"
        return {"name": point.point_name, "code": point.point_code, "kind": kind, "unit": point.unit}
    kind = "analog" if isinstance(point, PointYc) else "digital"
    return {"name": point.name, "code": point.code, "kind": kind, "unit": None, "station": point.rtu_addr}


def _eligible(model, channel_ids):
    query = select(model).where(model.channel_id.in_(channel_ids))
    if model is Dlt698Point:
        return query
    if model is OpcUaPoint:
        return query.where(model.point_type.in_((0, 1)))
    return query.where(model.enable.is_(True))


def _monitorable(point: PointDefinition, protocol: int) -> bool:
    if isinstance(point, Dlt698Point):
        return point.definition.get("data_type") not in (None, "Null", "Array", "Structure")
    if isinstance(point, OpcUaPoint):
        return point.point_type in (0, 1)
    return point.enable and looks_like_iec61850(point.reg_addr, point.fc) == (protocol == 4)


def _candidate_page(items, search: str, kind: str | None, offset: int, limit: int) -> dict:
    query = search.strip().casefold()
    matching = [
        item
        for item in items
        if (not kind or item["kind"] == kind)
        and (
            not query
            or any(query in item[key].casefold() for key in ("name", "code"))
            or (item["source"] == "iec61850" and query in item["point_id"].casefold())
        )
    ]
    matching.sort(
        key=lambda item: (item["code"].casefold(), item.get("station") or 0, item["source"], item["point_id"])
    )
    return {"items": matching[offset : offset + limit], "total": len(matching), "supported": True}


def candidates(channel_id: int, search: str, kind: str | None, offset: int, limit: int, controller=None) -> dict | None:
    with local_session() as session:
        channel = session.get(Channel, channel_id)
        if channel is None:
            return None
        sources = SOURCES_BY_PROTOCOL.get(channel.protocol_type, ())
        if not sources:
            return {"items": [], "total": 0, "supported": False}

        if channel.protocol_type == 4 and (catalog := _model_catalog(controller, channel_id)):
            added = _existing_model_entries(session, [channel_id])
            return _candidate_page(
                (
                    {
                        **_model_point_data(point, key),
                        "channel_id": channel_id,
                        "source": "iec61850",
                        "point_id": key,
                        "device_name": channel.name,
                        "already_added": (channel_id, key) in added,
                    }
                    for key, point in catalog.items()
                ),
                search,
                kind,
                offset,
                limit,
            )

        entries = session.execute(
            select(*(getattr(MonitoringEntry, f"{source}_id") for source in sources)).where(
                MonitoringEntry.channel_id == channel_id,
            )
        ).all()
        added = {source: {getattr(row, f"{source}_id") for row in entries} for source in sources}
        items = []
        for source in sources:
            for point in session.scalars(_eligible(MODELS[source], [channel_id])).all():
                if not _monitorable(point, channel.protocol_type):
                    continue
                data = _point_data(point)
                items.append(
                    {
                        **data,
                        "channel_id": channel_id,
                        "source": source,
                        "point_id": point.id,
                        "device_name": channel.name,
                        "already_added": point.id in added[source],
                    }
                )
        return _candidate_page(items, search, kind, offset, limit)


def source_point(entry: MonitoringEntry) -> PointDefinition | MonitoringIec61850Point | None:
    point = getattr(entry, entry.source)
    channel = entry.channel
    if isinstance(point, MonitoringIec61850Point):
        return point if channel is not None and channel.protocol_type == 4 else None
    if channel is None or point is None or point.channel_id != channel.id:
        return None
    if entry.source not in SOURCES_BY_PROTOCOL.get(channel.protocol_type, ()):
        return None
    return point if _monitorable(point, channel.protocol_type) else None


def entry_data(entry: MonitoringEntry) -> dict:
    point = source_point(entry)
    if isinstance(point, MonitoringIec61850Point) or point is None:
        data = {
            "name": entry.point_name,
            "code": entry.point_code,
            "kind": point.kind if point is not None else None,
            "unit": None,
        }
    else:
        data = _point_data(point)
    return {
        **data,
        "id": entry.id,
        "channel_id": entry.channel_id,
        "device_name": entry.channel.name if entry.channel else entry.device_name,
        "pinned": entry.pinned,
        "available": point is not None,
    }


def entries(ids: list[int] | None = None, *, pinned_only: bool = False) -> list[MonitoringEntry]:
    with local_session() as session:
        query = select(MonitoringEntry).order_by(MonitoringEntry.pinned.desc(), MonitoringEntry.id)
        if ids is not None:
            query = query.where(MonitoringEntry.id.in_(ids))
        if pinned_only:
            query = query.where(MonitoringEntry.pinned.is_(True))
        return list(session.scalars(query))


def entry_mappings(entry: MonitoringEntry) -> list[dict]:
    display = entry_data(entry)
    identity = (display["device_name"], display["code"])
    result = []
    for mapping in PointMappingService.get_all_mappings():
        target = {"device_name": mapping["device_name"], "point_code": mapping["target_point_code"]}
        target_matches = (target["device_name"], target["point_code"]) == identity
        try:
            configured = json.loads(mapping["source_point_codes"])
        except (TypeError, ValueError):
            configured = []
        sources = []
        for source in configured if isinstance(configured, list) else ():
            if isinstance(source, str):
                source = {"device_name": target["device_name"], "point_code": source}
            if isinstance(source, dict) and source.get("device_name") and source.get("point_code"):
                sources.append(
                    {
                        "device_name": source["device_name"],
                        "point_code": source["point_code"],
                        "alias": source.get("alias") or source["point_code"],
                    }
                )
        source_matches = any((source["device_name"], source["point_code"]) == identity for source in sources)
        if target_matches or source_matches:
            result.append(
                {
                    "id": mapping["id"],
                    "target": target,
                    "sources": sources,
                    "formula": mapping["formula"],
                    "enabled": mapping["enable"],
                    "is_source": source_matches,
                    "is_target": target_matches,
                }
            )
    return result


def _lock_board_writes(session: Session) -> None:
    if session.get_bind().dialect.name == "sqlite":
        # Reserve the writer before reading candidates, so concurrent retries see the committed entries.
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")


def add_entries(references: list[PointReference | Iec61850PointReference], controller=None) -> dict:
    grouped = defaultdict(set)
    for ref in references:
        if isinstance(ref, PointReference):
            grouped[ref.source].add(ref.point_id)

    with local_session() as session, session.begin():
        _lock_board_writes(session)
        channel_ids = sorted({ref.channel_id for ref in references})
        channels = {
            channel.id: channel
            for channel in session.scalars(
                select(Channel).where(Channel.id.in_(channel_ids)).order_by(Channel.id).with_for_update()
            )
        }
        model_channels = sorted(
            {
                ref.channel_id
                for ref in references
                if isinstance(ref, Iec61850PointReference)
                and ref.channel_id in channels
                and channels[ref.channel_id].protocol_type == 4
            }
        )
        model_catalogs = {channel_id: _model_catalog(controller, channel_id) for channel_id in model_channels}
        existing_models = _existing_model_entries(session, model_channels) if model_channels else {}
        sources = {}
        existing = {}
        for source, ids in grouped.items():
            model = MODELS[source]
            sources[source] = {
                point.id: point
                for point in session.scalars(_eligible(model, channel_ids).where(model.id.in_(ids)).with_for_update())
            }
            source_column = getattr(MonitoringEntry, f"{source}_id")
            existing[source] = dict(
                session.execute(
                    select(source_column, MonitoringEntry.id).where(
                        source_column.in_(ids),
                    )
                )
                .tuples()
                .all()
            )

        issues, added, already_added = [], [], []
        for ref in dict.fromkeys(references):
            channel = channels.get(ref.channel_id)
            if isinstance(ref, Iec61850PointReference):
                point = model_catalogs.get(ref.channel_id, {}).get(ref.point_id)
                compatible = channel is not None and channel.protocol_type == 4
                existing_id = existing_models.get((ref.channel_id, ref.point_id))
            else:
                point = sources[ref.source].get(ref.point_id)
                if point is not None and point.channel_id != ref.channel_id:
                    point = None
                compatible = (
                    channel is not None
                    and ref.source in SOURCES_BY_PROTOCOL.get(channel.protocol_type, ())
                    and point is not None
                    and _monitorable(point, channel.protocol_type)
                )
                existing_id = existing[ref.source].get(ref.point_id)

            if channel is None:
                reason = "missing"
            elif isinstance(ref, Iec61850PointReference) and not compatible:
                reason = "unsupported"
            elif point is None:
                reason = "missing"
            elif not compatible:
                reason = "unsupported"
            else:
                if existing_id is not None:
                    already_added.append(existing_id)
                else:
                    if isinstance(ref, Iec61850PointReference):
                        data = _model_point_data(point, ref.point_id)
                        source = {"iec61850": MonitoringIec61850Point(point_id=ref.point_id, kind=data["kind"])}
                    else:
                        data = _point_data(point)
                        source = {f"{ref.source}_id": point.id}
                    added.append(
                        MonitoringEntry(
                            channel_id=channel.id,
                            source=ref.source,
                            device_name=channel.name,
                            point_name=data["name"],
                            point_code=data["code"],
                            pinned=ref.pinned,
                            **source,
                        )
                    )
                continue
            issues.append(
                {
                    "channel_id": ref.channel_id,
                    "source": ref.source,
                    "point_id": ref.point_id,
                    "reason": reason,
                }
            )

        if issues:
            return {"added": [], "already_added": [], "issues": issues}
        session.add_all(added)
        session.flush()
        return {"added": [entry.id for entry in added], "already_added": already_added, "issues": []}


def set_pinned(entry_id: int, pinned: bool) -> bool:
    with local_session() as session, session.begin():
        statement = update(MonitoringEntry).where(MonitoringEntry.id == entry_id).values(pinned=pinned)
        return session.execute(statement).rowcount == 1


def remove_entry(entry_id: int) -> None:
    with local_session() as session, session.begin():
        session.execute(delete(MonitoringEntry).where(MonitoringEntry.id == entry_id))


def clear_entries() -> int:
    with local_session() as session, session.begin():
        return session.execute(delete(MonitoringEntry)).rowcount
