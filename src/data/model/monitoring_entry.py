"""A saved monitor entry survives removal of its source as a broken reference."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.data.model.base import Base
from src.data.model.channel import Channel
from src.data.model.dlt698 import Dlt698Point
from src.data.model.opcua_point import OpcUaPoint
from src.data.model.point_yc import PointYc
from src.data.model.point_yx import PointYx


class MonitoringEntry(Base):
    __tablename__ = "monitoring_entry"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("channel.id", ondelete="SET NULL"), index=True)
    yc_id: Mapped[int | None] = mapped_column(ForeignKey("point_yc.id", ondelete="SET NULL"), unique=True)
    yx_id: Mapped[int | None] = mapped_column(ForeignKey("point_yx.id", ondelete="SET NULL"), unique=True)
    opcua_id: Mapped[int | None] = mapped_column(ForeignKey("opcua_point.id", ondelete="SET NULL"), unique=True)
    dlt698_id: Mapped[int | None] = mapped_column(
        ForeignKey("dlt698_point.id", name="fk_monitoring_entry_dlt698", ondelete="SET NULL"), index=True, unique=True
    )
    source: Mapped[str] = mapped_column(String(12), nullable=False)
    device_name: Mapped[str] = mapped_column(String(64), nullable=False)
    point_name: Mapped[str] = mapped_column(String(255), nullable=False)
    point_code: Mapped[str] = mapped_column(String(128), nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    channel: Mapped[Channel | None] = relationship(lazy="joined")
    yc: Mapped[PointYc | None] = relationship(lazy="joined")
    yx: Mapped[PointYx | None] = relationship(lazy="joined")
    opcua: Mapped[OpcUaPoint | None] = relationship(lazy="joined")
    dlt698: Mapped[Dlt698Point | None] = relationship(lazy="joined")
    iec61850: Mapped["MonitoringIec61850Point | None"] = relationship(lazy="joined", cascade="all, delete-orphan")


class MonitoringIec61850Point(Base):
    """A model reference for a point that is registered in memory by IEC 61850."""

    __tablename__ = "monitoring_iec61850_point"

    entry_id: Mapped[int] = mapped_column(ForeignKey("monitoring_entry.id", ondelete="CASCADE"), primary_key=True)
    point_id: Mapped[str] = mapped_column(String(512), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
