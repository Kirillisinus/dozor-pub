"""Модели таблиц БД (SQLAlchemy 2). Описание — specs/001-app-skeleton/data-model.md."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Sequence,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import CHAR, REAL, Float


class Base(DeclarativeBase):
    pass


def _now_column() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=text("now()"))


class AppUser(Base):
    __tablename__ = "app_user"
    __table_args__ = (CheckConstraint("role IN (1, 2)", name="ck_app_user_role"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    login: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(150))
    role: Mapped[int] = mapped_column(SmallInteger)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = _now_column()


class VkBinding(Base):
    __tablename__ = "vk_binding"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_vk_binding_user_id"),
        UniqueConstraint("peer_id", name="uq_vk_binding_peer_id"),
        UniqueConstraint("code_digest", name="uq_vk_binding_code_digest"),
        CheckConstraint("peer_id > 0", name="ck_vk_binding_peer_id_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    peer_id: Mapped[int | None] = mapped_column(BigInteger)
    bound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_digest: Mapped[str | None] = mapped_column(CHAR(64))
    code_issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_error_code: Mapped[int | None] = mapped_column(Integer)
    delivery_error_reason: Mapped[str | None] = mapped_column(Text)
    delivery_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Session(Base):
    __tablename__ = "session"

    token_hash: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = _now_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Level(Base):
    __tablename__ = "level"
    __table_args__ = (
        CheckConstraint("plan_width > 0", name="ck_level_plan_width"),
        CheckConstraint("plan_height > 0", name="ck_level_plan_height"),
        Index("uq_level_name_lower", func.lower(text("name")), unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    sort_order: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    plan_path: Mapped[str | None] = mapped_column(String(255))
    plan_width: Mapped[int | None] = mapped_column(Integer)
    plan_height: Mapped[int | None] = mapped_column(Integer)


class Room(Base):
    """Помещение уровня: прямоугольник в долях плана (specs/003-electronic-map/data-model.md)."""

    __tablename__ = "room"
    __table_args__ = (
        CheckConstraint("x1 >= 0 AND x1 < x2 AND x2 <= 1", name="ck_room_x"),
        CheckConstraint("y1 >= 0 AND y1 < y2 AND y2 <= 1", name="ck_room_y"),
        CheckConstraint("source IN ('plan', 'manual')", name="ck_room_source"),
        Index("uq_room_level_name_lower", "level_id", func.lower(text("name")), unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    level_id: Mapped[int] = mapped_column(ForeignKey("level.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    x1: Mapped[float] = mapped_column(REAL)
    y1: Mapped[float] = mapped_column(REAL)
    x2: Mapped[float] = mapped_column(REAL)
    y2: Mapped[float] = mapped_column(REAL)
    source: Mapped[str] = mapped_column(String(10), server_default=text("'manual'"))


class Node(Base):
    __tablename__ = "node"
    __table_args__ = (
        CheckConstraint("pos_x BETWEEN 0 AND 1", name="ck_node_pos_x"),
        CheckConstraint("pos_y BETWEEN 0 AND 1", name="ck_node_pos_y"),
        CheckConstraint("source IN ('manual', 'lldp')", name="ck_node_source"),
        CheckConstraint("type IN ('switch', 'server', 'pc', 'printer', 'ap')", name="ck_node_type"),
        UniqueConstraint("stand_name", name="uq_node_stand_name"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    ip_address: Mapped[str] = mapped_column(INET, unique=True)
    type: Mapped[str] = mapped_column(String(20))
    location: Mapped[str | None] = mapped_column(String(200))
    responsible: Mapped[str | None] = mapped_column(String(150))
    stand_name: Mapped[str | None] = mapped_column(String(50))
    level_id: Mapped[int | None] = mapped_column(
        ForeignKey("level.id", ondelete="SET NULL"), index=True
    )
    pos_x: Mapped[float | None] = mapped_column(REAL)
    pos_y: Mapped[float | None] = mapped_column(REAL)
    room_id: Mapped[int | None] = mapped_column(ForeignKey("room.id", ondelete="SET NULL"))
    is_monitored: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    source: Mapped[str] = mapped_column(String(10), server_default=text("'manual'"))
    created_at: Mapped[datetime] = _now_column()


class MapSnapshot(Base):
    """Снимок карты: сеанс редактирования (kind = edit, не больше одного) или сохранённая карта."""

    __tablename__ = "map_snapshot"
    __table_args__ = (
        CheckConstraint("kind IN ('edit', 'save')", name="ck_map_snapshot_kind"),
        Index("uq_map_snapshot_edit", "kind", unique=True, postgresql_where=text("kind = 'edit'")),
        Index(
            "uq_map_snapshot_save_name",
            func.lower(text("name")),
            unique=True,
            postgresql_where=text("kind = 'save'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    name: Mapped[str | None] = mapped_column(String(100))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_column()
    data: Mapped[dict] = mapped_column(JSONB)


class Interface(Base):
    __tablename__ = "interface"
    __table_args__ = (UniqueConstraint("node_id", "if_index"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"))
    if_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str | None] = mapped_column(String(64))
    speed_bps: Mapped[int | None] = mapped_column(BigInteger)
    oper_status: Mapped[int | None] = mapped_column(SmallInteger)


class Link(Base):
    __tablename__ = "link"
    __table_args__ = (
        CheckConstraint("node_a_id < node_b_id", name="ck_link_node_order"),
        CheckConstraint("source IN ('manual', 'lldp')", name="ck_link_source"),
        UniqueConstraint("node_a_id", "node_b_id"),
    )

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    node_a_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"))
    node_b_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"))
    iface_a_id: Mapped[int | None] = mapped_column(ForeignKey("interface.id", ondelete="SET NULL"))
    iface_b_id: Mapped[int | None] = mapped_column(ForeignKey("interface.id", ondelete="SET NULL"))
    iface_a_name: Mapped[str | None] = mapped_column(String(64))
    iface_b_name: Mapped[str | None] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(10), server_default=text("'manual'"))


class NodeState(Base):
    __tablename__ = "node_state"
    __table_args__ = (
        CheckConstraint("state BETWEEN 0 AND 3", name="ck_node_state_state"),
        CheckConstraint("probe_state BETWEEN 0 AND 3", name="ck_node_state_probe_state"),
    )

    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    probe_state: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    suppressed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    primary_alarm_open: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    changed_at: Mapped[datetime] = _now_column()


class LinkState(Base):
    __tablename__ = "link_state"
    __table_args__ = (CheckConstraint("state BETWEEN 0 AND 3", name="ck_link_state_state"),)

    link_id: Mapped[int] = mapped_column(
        ForeignKey("link.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    changed_at: Mapped[datetime] = _now_column()


class Event(Base):
    __tablename__ = "event"
    __table_args__ = (
        CheckConstraint("severity BETWEEN 1 AND 3", name="ck_event_severity"),
        CheckConstraint("old_state BETWEEN 0 AND 3", name="ck_event_old_state"),
        CheckConstraint("new_state BETWEEN 0 AND 3", name="ck_event_new_state"),
        Index(
            "ix_event_unacked_alarm",
            "occurred_at",
            postgresql_where=text("ack_at IS NULL AND severity = 3"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), index=True
    )
    type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[int] = mapped_column(SmallInteger)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))
    # Ссылка журнала на опубликованную линию переживает правку карты и её удаление.
    link_id: Mapped[int | None] = mapped_column(Integer)
    interface_id: Mapped[int | None] = mapped_column(
        ForeignKey("interface.id", ondelete="SET NULL")
    )
    old_state: Mapped[int | None] = mapped_column(SmallInteger)
    new_state: Mapped[int | None] = mapped_column(SmallInteger)
    message: Mapped[str] = mapped_column(Text)
    parameter: Mapped[str | None] = mapped_column(String(16))
    value: Mapped[float | None] = mapped_column(Float)
    ack_user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


availability_publication_id_seq = Sequence(
    "availability_publication_id_seq", data_type=BigInteger, metadata=Base.metadata
)


class AvailabilityNotification(Base):
    __tablename__ = "availability_notification"
    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(confirmed_dependent_ids) = 'array'",
            name="ck_availability_notification_dependent_ids",
        ),
        CheckConstraint("unreachable_count >= 0", name="ck_availability_notification_count"),
        CheckConstraint(
            "(publication_id IS NULL AND message IS NULL AND unreachable_count IS NULL) "
            "OR (publication_id IS NOT NULL AND message IS NOT NULL)",
            name="ck_availability_notification_publication",
        ),
    )

    event_id: Mapped[int] = mapped_column(
        ForeignKey("event.id", ondelete="CASCADE"), primary_key=True
    )
    publication_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    confirmed_dependent_ids: Mapped[list[int]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    unreachable_count: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str | None] = mapped_column(Text)


class EventComment(Base):
    __tablename__ = "event_comment"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("event.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = _now_column()
    text: Mapped[str] = mapped_column(Text)


class IcmpMinute(Base):
    __tablename__ = "icmp_minute"
    __table_args__ = (
        CheckConstraint("ts = date_trunc('minute', ts, 'UTC')", name="ck_icmp_minute_ts"),
        CheckConstraint("probe_count > 0", name="ck_icmp_minute_probe_count"),
        CheckConstraint("reply_count BETWEEN 0 AND probe_count", name="ck_icmp_minute_reply_count"),
        CheckConstraint(
            "rtt_sum_ms >= 0 AND rtt_sum_ms < 'Infinity'::double precision",
            name="ck_icmp_minute_rtt_sum_ms",
        ),
    )

    node_id: Mapped[int] = mapped_column(
        ForeignKey("node.id", ondelete="CASCADE"), primary_key=True
    )
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    probe_count: Mapped[int] = mapped_column(Integer)
    reply_count: Mapped[int] = mapped_column(Integer)
    rtt_sum_ms: Mapped[float] = mapped_column(Float)


class Metric(Base):
    __tablename__ = "metric"
    __table_args__ = (
        Index("ix_metric_node_kind_ts", "node_id", "kind", "ts"),
        Index(
            "uq_metric_node_icmp_minute",
            "node_id",
            "kind",
            "ts",
            unique=True,
            postgresql_where=text("interface_id IS NULL AND kind IN ('rtt', 'loss')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    node_id: Mapped[int] = mapped_column(ForeignKey("node.id", ondelete="CASCADE"))
    interface_id: Mapped[int | None] = mapped_column(ForeignKey("interface.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    value: Mapped[float] = mapped_column(Float)


class Setting(Base):
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(String(255))


class StandAction(Base):
    __tablename__ = "stand_action"
    __table_args__ = (Index("ix_stand_action_at", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    at: Mapped[datetime] = _now_column()
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(30))
    stand_node: Mapped[str | None] = mapped_column(String(50))
    stand_iface: Mapped[str | None] = mapped_column(String(20))
    node_id: Mapped[int | None] = mapped_column(ForeignKey("node.id", ondelete="SET NULL"))
    link_id: Mapped[int | None] = mapped_column(ForeignKey("link.id", ondelete="SET NULL"))
    object_name: Mapped[str | None] = mapped_column(String(250))
    ok: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    result: Mapped[str | None] = mapped_column(Text)
    detected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
