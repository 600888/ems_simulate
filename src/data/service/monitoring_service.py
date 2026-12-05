"""Storage and point-directory queries for the shared monitoring board."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from src.data.controller.db import local_session
from src.data.model import Channel, MonitoringEntry, OpcUaPoint, PointYc, PointYx

Source = Literal["yc", "yx", "opcua"]
PointDefinition = PointYc | PointYx | OpcUaPoint
MODELS = {"yc": PointYc, "yx": PointYx, "opcua": OpcUaPoint}
SOURCES_BY_PROTOCOL = {0: ("yc", "yx"), 1: ("yc", "yx"), 2: ("yc", "yx"), 7: ("opcua",)}


@dataclass(frozen=True, slots=True)
class PointReference:
    channel_id: int
    source: Source
    point_id: int


def _point_data(point: PointDefinition) -> dict:
    if isinstance(point, OpcUaPoint):
        kind = "digital" if point.point_type == 1 else "analog"
        return {"name": point.point_name, "code": point.point_code, "kind": kind, "unit": point.unit}
    kind = "analog" if isinstance(point, PointYc) else "digital"
    return {"name": point.name, "code": point.code, "kind": kind, "unit": None, "station": point.rtu_addr}


def _eligible(model, channel_ids):
    query = select(model).where(model.channel_id.in_(channel_ids))
    if model is OpcUaPoint:
        return query.where(model.point_type.in_((0, 1)))
    return query.where(model.enable.is_(True))


def candidates(channel_id: int, search: str, kind: str | None, offset: int, limit: int) -> dict | None:
    with local_session() as session:
        channel = session.get(Channel, channel_id)
        if channel is None:
            return None
        sources = SOURCES_BY_PROTOCOL.get(channel.protocol_type, ())
        if not sources:
            return {"items": [], "total": 0, "supported": False}

        entries = session.execute(
            select(MonitoringEntry.yc_id, MonitoringEntry.yx_id, MonitoringEntry.opcua_id).where(
                MonitoringEntry.channel_id == channel_id,
            )
        ).all()
        added = {source: {getattr(row, f"{source}_id") for row in entries} for source in sources}
        items = []
        query = search.strip().casefold()
        for source in sources:
            for point in session.scalars(_eligible(MODELS[source], [channel_id])).all():
                data = _point_data(point)
                if (kind and data["kind"] != kind) or (
                    query and not any(query in str(data[key]).casefold() for key in ("name", "code"))
                ):
                    continue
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
        items.sort(key=lambda item: (item["code"].casefold(), item.get("station") or 0, item["source"]))
        return {"items": items[offset : offset + limit], "total": len(items), "supported": True}


def source_point(entry: MonitoringEntry) -> PointDefinition | None:
    point = getattr(entry, entry.source)
    channel = entry.channel
    if channel is None or point is None or point.channel_id != channel.id:
        return None
    if entry.source not in SOURCES_BY_PROTOCOL.get(channel.protocol_type, ()):
        return None
    if isinstance(point, OpcUaPoint):
        return point if point.point_type in (0, 1) else None
    return point if point.enable else None


def entry_data(entry: MonitoringEntry) -> dict:
    point = source_point(entry)
    data = (
        _point_data(point)
        if point is not None
        else {
            "name": entry.point_name,
            "code": entry.point_code,
            "kind": None,
            "unit": None,
        }
    )
    return {
        **data,
        "id": entry.id,
        "channel_id": entry.channel_id,
        "device_name": entry.channel.name if entry.channel else entry.device_name,
        "pinned": entry.pinned,
        "available": point is not None,
    }


def entries(ids: list[int] | None = None) -> list[MonitoringEntry]:
    with local_session() as session:
        query = select(MonitoringEntry).order_by(MonitoringEntry.pinned.desc(), MonitoringEntry.id)
        if ids is not None:
            query = query.where(MonitoringEntry.id.in_(ids))
        return list(session.scalars(query))


def _lock_board_writes(session: Session) -> None:
    if session.get_bind().dialect.name == "sqlite":
        # Reserve the writer before reading candidates, so concurrent retries see the committed entries.
        session.connection().exec_driver_sql("BEGIN IMMEDIATE")


def add_entries(references: list[PointReference]) -> dict:
    grouped = defaultdict(set)
    for ref in references:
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
            point = sources[ref.source].get(ref.point_id)
            if channel is None or point is None or point.channel_id != ref.channel_id:
                reason = "missing"
            elif ref.source not in SOURCES_BY_PROTOCOL.get(channel.protocol_type, ()):
                reason = "unsupported"
            else:
                existing_id = existing[ref.source].get(ref.point_id)
                if existing_id is not None:
                    already_added.append(existing_id)
                else:
                    data = _point_data(point)
                    added.append(
                        MonitoringEntry(
                            channel_id=channel.id,
                            source=ref.source,
                            device_name=channel.name,
                            point_name=data["name"],
                            point_code=data["code"],
                            **{f"{ref.source}_id": point.id},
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
