"""TGR-WRT Vehicle Status V4.4.1.

The V4 server deliberately retains the V3 aiohttp/WebSocket relay architecture.
Live route data remains room-scoped in memory. Mileage ledgers, stage definitions,
notification history, incident/equipment markers and an outstanding STOP CAR command are
backed up to SQLite and to the team browser so they can be restored after a service
restart. This application supplements, and never replaces, official rally safety
communications.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import hmac
import io
import json
import math
import os
import re
import secrets
import sqlite3
import struct
import time
import uuid
import zipfile
import zlib
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET

from aiohttp import WSMsgType, web

PUBLIC_DIR = Path(__file__).with_name("public")
TRACKER_TOKEN = os.getenv("TRACKER_TOKEN", "change-me-tracker")
VIEWER_TOKEN = os.getenv("VIEWER_TOKEN", "change-me-viewer")
HISTORY_LIMIT = max(100, int(os.getenv("HISTORY_LIMIT", "5000")))
SESSION_HISTORY_LIMIT = max(1, int(os.getenv("SESSION_HISTORY_LIMIT", "10")))
EVENT_LIMIT = max(50, int(os.getenv("EVENT_LIMIT", "500")))
MAX_ACCURACY_M = float(os.getenv("MAX_ACCURACY_M", "75"))
STATIONARY_SPEED_MPS = float(os.getenv("STATIONARY_SPEED_MPS", "1.5"))
MAX_PLAUSIBLE_SPEED_MPS = float(os.getenv("MAX_PLAUSIBLE_SPEED_MPS", "120"))
MILEAGE_DB_PATH = Path(os.getenv("MILEAGE_DB_PATH", "data/mileage.sqlite3"))
SYNC_CHUNK_SIZE = 250
HEARTBEAT_SECONDS = 10
MAX_STAGE_UPLOAD = 8 * 1024 * 1024
MAX_STAGE_POINTS = 20_000
MAX_STAGES = 50
MAX_EQUIPMENT_MARKERS = 500
MAX_GOOGLE_EARTH_SHARES = 50
GOOGLE_EARTH_REFRESH_SECONDS = 2
# The generated icon is 64 px. A 0.90 KML scale targets approximately 58 px
# while retaining Google Earth's normal constant-screen sizing.
GOOGLE_EARTH_MARKER_SCALE = 0.90
GOOGLE_EARTH_CAMERA_MIN_SPEED_MPS = 5.0 / 3.6
GOOGLE_EARTH_CAMERA_HEADING_TAU_SECONDS = 2.0
GOOGLE_EARTH_CAMERA_BEHIND_M = 300.0
GOOGLE_EARTH_CAMERA_FORWARD_M = 1_500.0
GOOGLE_EARTH_CAMERA_TILT_DEGREES = 75.0
GOOGLE_EARTH_CAMERA_ALTITUDE_M = round(
    (GOOGLE_EARTH_CAMERA_BEHIND_M + GOOGLE_EARTH_CAMERA_FORWARD_M)
    / math.tan(math.radians(GOOGLE_EARTH_CAMERA_TILT_DEGREES)),
    1,
)
GOOGLE_EARTH_CAMERA_HORIZONTAL_M = GOOGLE_EARTH_CAMERA_BEHIND_M + GOOGLE_EARTH_CAMERA_FORWARD_M
GOOGLE_EARTH_CAMERA_RANGE_M = round(
    math.hypot(GOOGLE_EARTH_CAMERA_HORIZONTAL_M, GOOGLE_EARTH_CAMERA_ALTITUDE_M),
    1,
)
ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def now_ms() -> int:
    return int(time.time() * 1000)


def new_id(prefix: str) -> str:
    return f"{prefix}-{now_ms()}-{uuid.uuid4().hex[:8]}"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def route_length_m(coords: list[list[float]]) -> float:
    return sum(haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(coords, coords[1:]))


def finite_number(value: Any, *, optional: bool = False) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("value must be finite")
    return number


def bounded_number(value: Any, low: float, high: float, name: str) -> float:
    number = finite_number(value)
    assert number is not None
    if not low <= number <= high:
        raise ValueError(f"{name} is out of range")
    return number


def date_key(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).date().isoformat()


@dataclass(slots=True)
class TrackPoint:
    seq: int
    lat: float
    lon: float
    accuracy: float
    speed_mps: float | None
    heading: float | None
    altitude: float | None
    gps_time_ms: int
    received_ms: int
    battery_pct: float | None = None
    noise_dbfs: float | None = None
    noise_active: bool | None = None
    accel_g: float | None = None
    motion_active: bool | None = None

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SessionRecord:
    id: str = field(default_factory=lambda: new_id("session"))
    name: str = "Initial session"
    started_ms: int = field(default_factory=now_ms)
    ended_ms: int | None = None
    points: deque[TrackPoint] = field(default_factory=lambda: deque(maxlen=HISTORY_LIMIT))
    next_seq: int = 1
    distance_m: float = 0.0
    max_speed_mps: float = 0.0
    daily_m: dict[str, float] = field(default_factory=dict)

    @property
    def latest(self) -> TrackPoint | None:
        return self.points[-1] if self.points else None

    def summary(self, current: bool = False) -> dict[str, Any]:
        end_ms = self.ended_ms or (self.latest.received_ms if self.latest else now_ms())
        return {
            "id": self.id, "name": self.name, "started_ms": self.started_ms,
            "ended_ms": self.ended_ms, "duration_ms": max(0, end_ms - self.started_ms),
            "point_count": len(self.points), "distance_m": round(self.distance_m, 2),
            "max_speed_mps": round(self.max_speed_mps, 3), "daily_m": self.daily_m,
            "current": current,
        }


@dataclass
class MileageRecord:
    id: str
    session_id: str
    date: str
    name: str
    stage_name: str | None
    started_ms: int
    ended_ms: int
    distance_m: float
    duration_ms: int
    max_speed_mps: float
    included: bool = True

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EventRecord:
    id: str
    kind: str
    created_ms: int
    source: str
    lat: float | None = None
    lon: float | None = None
    speed_mps: float | None = None
    detail: str | None = None
    delivered_ms: int | None = None
    acknowledged_ms: int | None = None
    acknowledged_by: str | None = None
    muted_ms: int | None = None
    resolved_ms: int | None = None
    marker_deleted_ms: int | None = None
    history_deleted_ms: int | None = None

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StageRecord:
    id: str
    name: str
    filename: str
    coords: list[list[float]]
    length_m: float
    visible: bool = True
    start_enabled: bool = True
    start_distance_m: float = 50.0
    finish_enabled: bool = True
    finish_distance_m: float = 50.0

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EquipmentMarker:
    id: str
    kind: str
    name: str
    lat: float
    lon: float
    accuracy: float
    gps_time_ms: int
    created_ms: int
    updated_ms: int

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StopCarState:
    id: str
    sent_ms: int
    delivered_ms: int | None = None
    crew_ack_ms: int | None = None
    team_ack_ms: int | None = None
    resolved_ms: int | None = None
    repeat_count: int = 1

    def wire(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_MONITORING = {
    "noise_enabled": False, "noise_threshold_dbfs": -28.0,
    "noise_duration_ms": 1500, "incident_enabled": True,
    "incident_threshold_g": 2.5, "incident_cooldown_ms": 30000,
}
DEFAULT_SERVICE = {
    "lat": None, "lon": None, "diameter_m": 20.0,
    "confirm_seconds": 3.0, "hysteresis_m": 5.0,
}
DEFAULT_IDENTITY = {"preset": "EE", "initials": "EE", "color": "#e31937"}
IDENTITY_COLORS = {
    "EE": "#e31937", "OS": "#00a7d8", "SP": "#7b3fc6",
    "TK": "#168f49", "OI": "#f1b900", "KR": "#12151a", "CUSTOM": "#68717c",
}
DEFAULT_GOOGLE_EARTH = {
    "trail_visible": True,
    "trail_start_session_id": None,
    "trail_start_seq": 1,
    "follow_enabled": False,
    "updated_ms": 0,
}


class MileageStore:
    """Small SQLite ledger. Set MILEAGE_DB_PATH to a mounted Render disk for server persistence."""

    def __init__(self, path: Path):
        self.path = path
        self.available = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS mileage (room TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_ms INTEGER NOT NULL)")
            self.available = True
        except OSError:
            pass

    def load(self, room: str) -> dict[str, Any] | None:
        if not self.available:
            return None
        try:
            with sqlite3.connect(self.path) as conn:
                row = conn.execute("SELECT payload FROM mileage WHERE room=?", (room,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, json.JSONDecodeError):
            return None

    def save(self, room: str, payload: dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            with sqlite3.connect(self.path) as conn:
                conn.execute(
                    "INSERT INTO mileage(room,payload,updated_ms) VALUES(?,?,?) ON CONFLICT(room) DO UPDATE SET payload=excluded.payload,updated_ms=excluded.updated_ms",
                    (room, json.dumps(payload, separators=(",", ":")), now_ms()),
                )
        except sqlite3.Error:
            return


MILEAGE_STORE = MileageStore(MILEAGE_DB_PATH)


class OperationalStore:
    """SQLite-backed stages, events, markers and STOP CAR state.

    The database path intentionally follows ``MILEAGE_DB_PATH`` so one mounted
    Render disk protects both mileage and operational state.
    """

    def __init__(self, path: Path):
        self.path = path
        self.available = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS operational_state (room TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_ms INTEGER NOT NULL)")
            self.available = True
        except OSError:
            pass

    def load(self, room: str) -> dict[str, Any] | None:
        if not self.available:
            return None
        try:
            with sqlite3.connect(self.path) as conn:
                row = conn.execute("SELECT payload FROM operational_state WHERE room=?", (room,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, json.JSONDecodeError):
            return None

    def save(self, room: str, payload: dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            with sqlite3.connect(self.path) as conn:
                conn.execute(
                    "INSERT INTO operational_state(room,payload,updated_ms) VALUES(?,?,?) ON CONFLICT(room) DO UPDATE SET payload=excluded.payload,updated_ms=excluded.updated_ms",
                    (room, json.dumps(payload, separators=(",", ":")), int(payload.get("updated_ms", now_ms()))),
                )
        except sqlite3.Error:
            return


OPERATIONAL_STORE = OperationalStore(MILEAGE_DB_PATH)


class GoogleEarthStore:
    """Revocable read-only KML shares and Google Earth display settings."""

    def __init__(self, path: Path):
        self.path = path
        self.available = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(path) as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS google_earth_shares ("
                    "id TEXT PRIMARY KEY, room TEXT NOT NULL, label TEXT NOT NULL, "
                    "token_hash TEXT NOT NULL, created_ms INTEGER NOT NULL, revoked_ms INTEGER)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS google_earth_shares_room "
                    "ON google_earth_shares(room, revoked_ms)"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS google_earth_settings ("
                    "room TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_ms INTEGER NOT NULL)"
                )
            self.available = True
        except (OSError, sqlite3.Error):
            pass

    @staticmethod
    def token_hash(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_share(self, room: str, label: str) -> tuple[dict[str, Any], str]:
        if not self.available:
            raise RuntimeError("Google Earth sharing storage is unavailable")
        share_id = new_id("earth")
        token = secrets.token_urlsafe(32)
        created = now_ms()
        with sqlite3.connect(self.path) as conn:
            active = conn.execute(
                "SELECT COUNT(*) FROM google_earth_shares WHERE room=? AND revoked_ms IS NULL", (room,)
            ).fetchone()[0]
            if active >= MAX_GOOGLE_EARTH_SHARES:
                raise ValueError("Google Earth share limit reached")
            conn.execute(
                "INSERT INTO google_earth_shares(id,room,label,token_hash,created_ms,revoked_ms) "
                "VALUES(?,?,?,?,?,NULL)",
                (share_id, room, label, self.token_hash(token), created),
            )
        return {"id": share_id, "label": label, "created_ms": created}, token

    def list_shares(self, room: str) -> list[dict[str, Any]]:
        if not self.available:
            return []
        try:
            with sqlite3.connect(self.path) as conn:
                rows = conn.execute(
                    "SELECT id,label,created_ms FROM google_earth_shares "
                    "WHERE room=? AND revoked_ms IS NULL ORDER BY created_ms DESC", (room,)
                ).fetchall()
            return [{"id": row[0], "label": row[1], "created_ms": row[2]} for row in rows]
        except sqlite3.Error:
            return []

    def revoke_share(self, room: str, share_id: str) -> bool:
        if not self.available:
            return False
        try:
            with sqlite3.connect(self.path) as conn:
                cursor = conn.execute(
                    "UPDATE google_earth_shares SET revoked_ms=? "
                    "WHERE room=? AND id=? AND revoked_ms IS NULL", (now_ms(), room, share_id)
                )
            return cursor.rowcount == 1
        except sqlite3.Error:
            return False

    def authenticate(self, room: str, token: str) -> bool:
        if not self.available or not token:
            return False
        token_hash = self.token_hash(token)
        try:
            with sqlite3.connect(self.path) as conn:
                rows = conn.execute(
                    "SELECT token_hash FROM google_earth_shares "
                    "WHERE room=? AND revoked_ms IS NULL", (room,)
                ).fetchall()
            return any(hmac.compare_digest(token_hash, row[0]) for row in rows)
        except sqlite3.Error:
            return False

    def load_settings(self, room: str) -> dict[str, Any]:
        settings = dict(DEFAULT_GOOGLE_EARTH)
        if not self.available:
            return settings
        try:
            with sqlite3.connect(self.path) as conn:
                row = conn.execute("SELECT payload FROM google_earth_settings WHERE room=?", (room,)).fetchone()
            if row:
                raw = json.loads(row[0])
                settings.update({
                    "trail_visible": bool(raw.get("trail_visible", True)),
                    "trail_start_session_id": safe_id(raw.get("trail_start_session_id")),
                    "trail_start_seq": max(1, int(raw.get("trail_start_seq", 1))),
                    "follow_enabled": bool(raw.get("follow_enabled", False)),
                    "updated_ms": max(0, int(raw.get("updated_ms", 0))),
                })
        except (sqlite3.Error, json.JSONDecodeError, TypeError, ValueError):
            pass
        return settings

    def save_settings(self, room: str, settings: dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            with sqlite3.connect(self.path) as conn:
                conn.execute(
                    "INSERT INTO google_earth_settings(room,payload,updated_ms) VALUES(?,?,?) "
                    "ON CONFLICT(room) DO UPDATE SET payload=excluded.payload,updated_ms=excluded.updated_ms",
                    (room, json.dumps(settings, separators=(",", ":")), int(settings["updated_ms"])),
                )
        except sqlite3.Error:
            return


GOOGLE_EARTH_STORE = GoogleEarthStore(MILEAGE_DB_PATH)


@dataclass
class RoomState:
    name: str
    current: SessionRecord = field(default_factory=SessionRecord)
    history: deque[SessionRecord] = field(default_factory=lambda: deque(maxlen=SESSION_HISTORY_LIMIT))
    trackers: set[web.WebSocketResponse] = field(default_factory=set)
    viewers: set[web.WebSocketResponse] = field(default_factory=set)
    last_gps_received_ms: int | None = None
    last_raw: dict[str, Any] | None = None
    recent_client_ids: dict[str, tuple[str, int, bool, str]] = field(default_factory=dict)
    events: dict[str, EventRecord] = field(default_factory=dict)
    event_order: deque[str] = field(default_factory=deque)
    monitoring: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_MONITORING))
    service: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_SERVICE))
    service_inside: bool | None = None
    service_candidate: bool | None = None
    service_candidate_since_ms: int | None = None
    identity: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_IDENTITY))
    stages: dict[str, StageRecord] = field(default_factory=dict)
    stage_order: list[str] = field(default_factory=list)
    proximity_inside: set[str] = field(default_factory=set)
    selected_stage_id: str | None = None
    stop_car: StopCarState | None = None
    trip_distance_m: float = 0.0
    trip_started_ms: int = field(default_factory=now_ms)
    recorded_total_m: float = 0.0
    mileage_records: list[MileageRecord] = field(default_factory=list)
    ledger_restored: bool = False
    operational_updated_ms: int = 0
    stage_updated_ms: int = 0
    equipment_markers: dict[str, EquipmentMarker] = field(default_factory=dict)
    equipment_order: list[str] = field(default_factory=list)
    google_earth: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_GOOGLE_EARTH))
    google_earth_camera_heading: float | None = None
    google_earth_camera_session_id: str | None = None
    google_earth_camera_last_seq: int = 0
    google_earth_camera_last_point_ms: int | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        saved = MILEAGE_STORE.load(self.name)
        if saved:
            self.restore_ledger(saved, allow_older=True)
        operational = OPERATIONAL_STORE.load(self.name)
        if operational:
            self.restore_operational(operational, allow_older=True)
        self.google_earth = GOOGLE_EARTH_STORE.load_settings(self.name)

    def session_summaries(self) -> list[dict[str, Any]]:
        return [self.current.summary(True), *[s.summary(False) for s in reversed(self.history)]]

    def find_session(self, session_id: str) -> SessionRecord | None:
        if self.current.id == session_id:
            return self.current
        return next((item for item in self.history if item.id == session_id), None)

    def today_m(self) -> float:
        today = date_key(now_ms())
        return sum(r.distance_m for r in self.mileage_records if r.date == today) + self.current.daily_m.get(today, 0.0)

    def mileage_payload(self) -> dict[str, Any]:
        return {
            "trip_m": round(self.trip_distance_m, 2), "trip_started_ms": self.trip_started_ms,
            "session_m": round(self.current.distance_m, 2), "session_name": self.current.name,
            "session_started_ms": self.current.started_ms, "today_m": round(self.today_m(), 2),
            "current_daily_m": self.current.daily_m,
            "total_m": round(self.recorded_total_m, 2),
            "records": [r.wire() for r in self.mileage_records], "updated_ms": now_ms(),
            "storage": "sqlite+browser" if MILEAGE_STORE.available else "browser-backup",
        }

    def persist(self) -> None:
        MILEAGE_STORE.save(self.name, self.mileage_payload())

    def operational_payload(self) -> dict[str, Any]:
        return {
            "events": self.event_list(),
            "stages": self.stage_list(),
            "selected_stage_id": self.selected_stage_id,
            "equipment_markers": self.equipment_marker_list(),
            "stop_car": self.stop_car.wire() if self.stop_car else None,
            "updated_ms": self.operational_updated_ms,
            "stage_updated_ms": self.stage_updated_ms,
            "storage": "sqlite+browser" if OPERATIONAL_STORE.available else "browser-backup",
        }

    def persist_operational(self) -> None:
        self.operational_updated_ms = max(now_ms(), self.operational_updated_ms + 1)
        OPERATIONAL_STORE.save(self.name, self.operational_payload())

    def persist_google_earth(self) -> None:
        self.google_earth["updated_ms"] = max(now_ms(), int(self.google_earth.get("updated_ms", 0)) + 1)
        GOOGLE_EARTH_STORE.save_settings(self.name, self.google_earth)

    def touch_stages(self) -> None:
        self.stage_updated_ms = max(now_ms(), self.stage_updated_ms + 1)

    def parse_stages(self, data: dict[str, Any]) -> tuple[dict[str, StageRecord], list[str], str | None]:
        """Validate an isolated stage snapshot without changing live room state."""
        stages: dict[str, StageRecord] = {}
        stage_order: list[str] = []
        for raw in data.get("stages", [])[:MAX_STAGES]:
            if not isinstance(raw, dict):
                continue
            sid = safe_id(raw.get("id"))
            coords_raw = raw.get("coords")
            if sid is None or not isinstance(coords_raw, list) or len(coords_raw) < 2:
                continue
            step = max(1, math.ceil(len(coords_raw) / MAX_STAGE_POINTS))
            coords = [
                [bounded_number(item[0], -90, 90, "stage latitude"), bounded_number(item[1], -180, 180, "stage longitude")]
                for item in coords_raw[::step] if isinstance(item, list) and len(item) >= 2
            ]
            if len(coords) < 2:
                continue
            stage = StageRecord(
                id=sid, name=str(raw.get("name") or "Stage")[:80], filename=str(raw.get("filename") or "stage")[:160],
                coords=coords, length_m=route_length_m(coords), visible=bool(raw.get("visible", True)),
                start_enabled=bool(raw.get("start_enabled", True)), start_distance_m=bounded_number(raw.get("start_distance_m", 50), 10, 10_000, "start distance"),
                finish_enabled=bool(raw.get("finish_enabled", True)), finish_distance_m=bounded_number(raw.get("finish_distance_m", 50), 10, 10_000, "finish distance"),
            )
            stages[sid] = stage
            stage_order.append(sid)
        selected = safe_id(data.get("selected_stage_id"))
        selected_stage_id = selected if selected in stages else (stage_order[0] if stage_order else None)
        return stages, stage_order, selected_stage_id

    def restore_stages(self, data: dict[str, Any], *, allow_older: bool = False) -> bool:
        """Restore only stages, so a browser recovery cannot replace alerts or STOP CAR."""
        try:
            incoming_updated = max(0, int(data.get("updated_ms", 0)))
            if not allow_older and incoming_updated <= self.stage_updated_ms:
                return False
            stages, stage_order, selected = self.parse_stages(data)
        except (TypeError, ValueError):
            return False
        self.stages, self.stage_order, self.selected_stage_id = stages, stage_order, selected
        self.stage_updated_ms = incoming_updated if allow_older else max(now_ms(), incoming_updated, self.stage_updated_ms + 1)
        if not allow_older:
            self.persist_operational()
        return True

    def restore_operational(self, data: dict[str, Any], *, allow_older: bool = False, restore_stages: bool = True) -> bool:
        """Validate and restore browser/SQLite operational state."""
        try:
            incoming_updated = max(0, int(data.get("updated_ms", 0)))
        except (TypeError, ValueError):
            return False
        if not allow_older and incoming_updated <= self.operational_updated_ms:
            return False

        try:
            stages, stage_order, selected = self.parse_stages(data) if restore_stages else (self.stages, self.stage_order, self.selected_stage_id)
        except (TypeError, ValueError):
            return False

        events: dict[str, EventRecord] = {}
        event_order: deque[str] = deque()
        event_fields = {field_name for field_name in EventRecord.__dataclass_fields__}
        try:
            for raw in list(reversed(data.get("events", [])[:EVENT_LIMIT])):
                if not isinstance(raw, dict):
                    continue
                event_id = safe_id(raw.get("id"))
                kind = raw.get("kind")
                if event_id is None or not isinstance(kind, str) or not kind:
                    continue
                clean = {key: raw.get(key) for key in event_fields if key in raw}
                clean.update({"id": event_id, "kind": kind[:80], "created_ms": int(raw.get("created_ms", 0)), "source": str(raw.get("source", "restored"))[:80]})
                event = EventRecord(**clean)
                events[event_id] = event
                event_order.append(event_id)
        except (TypeError, ValueError):
            return False

        stop_car = None
        raw_stop = data.get("stop_car")
        if isinstance(raw_stop, dict) and safe_id(raw_stop.get("id")):
            try:
                stop_car = StopCarState(
                    id=raw_stop["id"], sent_ms=int(raw_stop.get("sent_ms", 0)),
                    delivered_ms=raw_stop.get("delivered_ms"), crew_ack_ms=raw_stop.get("crew_ack_ms"),
                    team_ack_ms=raw_stop.get("team_ack_ms"), resolved_ms=raw_stop.get("resolved_ms"),
                    repeat_count=max(1, int(raw_stop.get("repeat_count", 1))),
                )
            except (TypeError, ValueError):
                stop_car = None

        equipment_markers: dict[str, EquipmentMarker] = {}
        equipment_order: list[str] = []
        raw_equipment = data.get("equipment_markers")
        if raw_equipment is None:
            equipment_markers = dict(self.equipment_markers)
            equipment_order = list(self.equipment_order)
        try:
            for raw in (raw_equipment or [])[:MAX_EQUIPMENT_MARKERS]:
                if not isinstance(raw, dict):
                    continue
                marker_id = safe_id(raw.get("id"))
                marker_kind = str(raw.get("kind", "")).lower()
                if marker_id is None or marker_kind not in {"radio", "beacon"}:
                    continue
                marker = EquipmentMarker(
                    id=marker_id,
                    kind=marker_kind,
                    name=str(raw.get("name") or marker_kind.upper())[:80],
                    lat=bounded_number(raw.get("lat"), -90, 90, "marker latitude"),
                    lon=bounded_number(raw.get("lon"), -180, 180, "marker longitude"),
                    accuracy=bounded_number(raw.get("accuracy", 0), 0, 100_000, "marker accuracy"),
                    gps_time_ms=max(1, int(raw.get("gps_time_ms", raw.get("created_ms", 0)))),
                    created_ms=max(1, int(raw.get("created_ms", 0))),
                    updated_ms=max(1, int(raw.get("updated_ms", raw.get("created_ms", 0)))),
                )
                equipment_markers[marker.id] = marker
                equipment_order.append(marker.id)
        except (TypeError, ValueError):
            return False

        self.stages, self.stage_order, self.selected_stage_id = stages, stage_order, selected
        if restore_stages:
            try:
                self.stage_updated_ms = max(0, int(data.get("stage_updated_ms", incoming_updated if stages else 0)))
            except (TypeError, ValueError):
                self.stage_updated_ms = incoming_updated if stages else 0
        self.events, self.event_order = events, event_order
        self.equipment_markers, self.equipment_order = equipment_markers, equipment_order
        self.stop_car = stop_car
        self.operational_updated_ms = incoming_updated
        if not allow_older:
            self.persist_operational()
        return True

    def restore_ledger(self, data: dict[str, Any], *, allow_older: bool = False) -> None:
        try:
            total = max(0.0, float(data.get("total_m", 0)))
            records = []
            for raw in data.get("records", [])[:5000]:
                records.append(MileageRecord(
                    id=str(raw["id"]), session_id=str(raw.get("session_id", "restored")),
                    date=str(raw["date"]), name=str(raw.get("name", "Session"))[:80],
                    stage_name=(str(raw["stage_name"])[:80] if raw.get("stage_name") else None),
                    started_ms=int(raw.get("started_ms", 0)), ended_ms=int(raw.get("ended_ms", 0)),
                    distance_m=max(0.0, float(raw.get("distance_m", 0))),
                    duration_ms=max(0, int(raw.get("duration_ms", 0))),
                    max_speed_mps=max(0.0, float(raw.get("max_speed_mps", 0))),
                    included=bool(raw.get("included", True)),
                ))
        except (KeyError, TypeError, ValueError):
            return
        if allow_older or total >= self.recorded_total_m:
            self.recorded_total_m = total
            self.mileage_records = records
            self.trip_distance_m = max(0.0, float(data.get("trip_m", 0)))
            self.trip_started_ms = int(data.get("trip_started_ms", now_ms()))
            self.current.name = str(data.get("session_name", "Restored session"))[:80]
            self.current.started_ms = int(data.get("session_started_ms", now_ms()))
            self.current.distance_m = max(0.0, float(data.get("session_m", 0)))
            daily = data.get("current_daily_m")
            if isinstance(daily, dict):
                self.current.daily_m = {str(day): max(0.0, float(distance)) for day, distance in daily.items()}
            self.ledger_restored = True

    def close_current_session(self) -> None:
        stamp = now_ms()
        old = self.current
        old.ended_ms = stamp
        if old.points:
            self.history.append(old)
        stage_name = self.stages.get(self.selected_stage_id).name if self.selected_stage_id in self.stages else None
        for day, distance in old.daily_m.items():
            if distance <= 0:
                continue
            self.mileage_records.append(MileageRecord(
                id=new_id("mileage"), session_id=old.id, date=day, name=old.name,
                stage_name=stage_name, started_ms=old.started_ms, ended_ms=stamp,
                distance_m=round(distance, 2), duration_ms=max(0, stamp - old.started_ms),
                max_speed_mps=old.max_speed_mps,
            ))
        self.mileage_records = self.mileage_records[-5000:]

    def start_new_session(self, name: str) -> SessionRecord:
        self.close_current_session()
        self.current = SessionRecord(name=name[:80])
        self.trip_distance_m = 0.0
        self.trip_started_ms = now_ms()
        self.last_raw = None
        self.persist()
        return self.current

    def add_event(self, event: EventRecord) -> None:
        self.events[event.id] = event
        self.event_order.append(event.id)
        while len(self.event_order) > EVENT_LIMIT:
            self.events.pop(self.event_order.popleft(), None)
        self.persist_operational()

    def event_list(self) -> list[dict[str, Any]]:
        return [self.events[eid].wire() for eid in reversed(self.event_order) if eid in self.events]

    def stage_list(self) -> list[dict[str, Any]]:
        return [self.stages[sid].wire() for sid in self.stage_order if sid in self.stages]

    def equipment_marker_list(self) -> list[dict[str, Any]]:
        return [self.equipment_markers[mid].wire() for mid in self.equipment_order if mid in self.equipment_markers]

    def next_equipment_name(self, kind: str) -> str:
        prefix = kind.upper()
        highest = 0
        count = 0
        pattern = re.compile(rf"^{re.escape(prefix)}\s+(\d+)$", re.IGNORECASE)
        for marker in self.equipment_markers.values():
            if marker.kind != kind:
                continue
            count += 1
            match = pattern.fullmatch(marker.name.strip())
            if match:
                highest = max(highest, int(match.group(1)))
        return f"{prefix} {max(highest, count) + 1:02d}"


ROOMS: dict[str, RoomState] = {}


def get_room(name: str) -> RoomState:
    return ROOMS.setdefault(name, RoomState(name=name))


def safe_room(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    room = value.strip()
    return room if room and len(room) <= 64 and all(c.isalnum() or c in "-_." for c in room) else None


def safe_id(value: Any) -> str | None:
    return value if isinstance(value, str) and ID_PATTERN.fullmatch(value) else None


def normalize_position(payload: dict[str, Any], received_ms: int) -> dict[str, Any]:
    lat = bounded_number(payload.get("lat"), -90, 90, "latitude")
    lon = bounded_number(payload.get("lon"), -180, 180, "longitude")
    accuracy = bounded_number(payload.get("accuracy"), 0, 100_000, "accuracy")
    speed = finite_number(payload.get("speed_mps"), optional=True)
    heading = finite_number(payload.get("heading"), optional=True)
    altitude = finite_number(payload.get("altitude"), optional=True)
    gps_time = payload.get("gps_time_ms")
    if not isinstance(gps_time, int) or gps_time <= 0:
        gps_time = received_ms
    return {
        "lat": lat, "lon": lon, "accuracy": accuracy,
        "speed_mps": max(0.0, speed) if speed is not None else None,
        "heading": heading % 360 if heading is not None else None,
        "altitude": altitude, "gps_time_ms": gps_time, "received_ms": received_ms,
        "battery_pct": bounded_number(payload["battery_pct"], 0, 100, "battery") if payload.get("battery_pct") is not None else None,
        "noise_dbfs": bounded_number(payload["noise_dbfs"], -160, 0, "noise") if payload.get("noise_dbfs") is not None else None,
        "noise_active": payload.get("noise_active") if isinstance(payload.get("noise_active"), bool) else None,
        "accel_g": bounded_number(payload["accel_g"], 0, 50, "acceleration") if payload.get("accel_g") is not None else None,
        "motion_active": payload.get("motion_active") if isinstance(payload.get("motion_active"), bool) else None,
    }


def add_position(room: RoomState, payload: dict[str, Any]) -> tuple[bool, str, TrackPoint | None]:
    received = now_ms()
    raw = normalize_position(payload, received)
    room.last_raw = raw
    if raw["accuracy"] > MAX_ACCURACY_M:
        return False, "poor_accuracy", None
    latest = room.current.latest
    distance = 0.0
    if latest:
        elapsed = max(0.001, (raw["gps_time_ms"] - latest.gps_time_ms) / 1000)
        distance = haversine_m(latest.lat, latest.lon, raw["lat"], raw["lon"])
        if distance / elapsed > MAX_PLAUSIBLE_SPEED_MPS:
            return False, "implausible_jump", None
        if distance < max(2.0, raw["accuracy"] * 0.35) and (raw["speed_mps"] or 0) < STATIONARY_SPEED_MPS:
            distance = 0.0
    point = TrackPoint(seq=room.current.next_seq, **raw)
    room.current.next_seq += 1
    room.current.points.append(point)
    room.current.distance_m += distance
    room.current.max_speed_mps = max(room.current.max_speed_mps, point.speed_mps or 0.0)
    day = date_key(point.gps_time_ms)
    room.current.daily_m[day] = room.current.daily_m.get(day, 0.0) + distance
    room.trip_distance_m += distance
    room.recorded_total_m += distance
    room.last_gps_received_ms = received
    room.persist()
    return True, "accepted", point


def event_snapshot(room: RoomState) -> dict[str, float | None]:
    p = room.current.latest
    return {"lat": p.lat if p else None, "lon": p.lon if p else None, "speed_mps": p.speed_mps if p else None}


def make_event(room: RoomState, kind: str, source: str, *, event_id: str | None = None, detail: str | None = None) -> EventRecord:
    event = EventRecord(id=event_id or new_id("event"), kind=kind, created_ms=now_ms(), source=source, detail=detail, **event_snapshot(room))
    room.add_event(event)
    return event


def evaluate_service(room: RoomState) -> EventRecord | None:
    p, cfg = room.current.latest, room.service
    if p is None or cfg["lat"] is None:
        return None
    distance = haversine_m(p.lat, p.lon, cfg["lat"], cfg["lon"])
    radius = cfg["diameter_m"] / 2
    threshold = radius + (cfg["hysteresis_m"] if room.service_inside is True else -cfg["hysteresis_m"])
    observed = distance <= max(0, threshold)
    stamp = now_ms()
    if observed != room.service_candidate:
        room.service_candidate, room.service_candidate_since_ms = observed, stamp
        return None
    if stamp - (room.service_candidate_since_ms or stamp) < cfg["confirm_seconds"] * 1000:
        return None
    if room.service_inside is None:
        room.service_inside = observed
        return None
    if observed == room.service_inside:
        return None
    room.service_inside = observed
    return make_event(room, "service_arrival" if observed else "service_departure", "server")


def evaluate_stage_proximity(room: RoomState) -> list[EventRecord]:
    p = room.current.latest
    if p is None:
        return []
    created: list[EventRecord] = []
    for stage in room.stages.values():
        for endpoint, enabled, threshold, coord in (
            ("start", stage.start_enabled, stage.start_distance_m, stage.coords[0]),
            ("finish", stage.finish_enabled, stage.finish_distance_m, stage.coords[-1]),
        ):
            key = f"{stage.id}:{endpoint}"
            distance = haversine_m(p.lat, p.lon, coord[0], coord[1])
            if enabled and distance <= threshold and key not in room.proximity_inside:
                room.proximity_inside.add(key)
                created.append(make_event(room, f"stage_{endpoint}_approach", "server", detail=f"{stage.name} · {round(distance)} m"))
            elif distance > threshold + max(25.0, threshold * 0.15):
                room.proximity_inside.discard(key)
    return created


async def send_json(ws: web.WebSocketResponse, payload: dict[str, Any]) -> bool:
    if ws.closed:
        return False
    try:
        await ws.send_json(payload)
        return True
    except (ConnectionResetError, RuntimeError):
        return False


async def broadcast(sockets: set[web.WebSocketResponse], payload: dict[str, Any]) -> None:
    dead = [ws for ws in list(sockets) if not await send_json(ws, payload)]
    for ws in dead:
        sockets.discard(ws)


def room_state_payload(room: RoomState) -> dict[str, Any]:
    return {
        "type": "room_state", "room": room.name, "session": room.current.summary(True),
        "sessions": room.session_summaries(), "events": room.event_list(),
        "last_gps_received_ms": room.last_gps_received_ms,
        "monitoring": room.monitoring, "service": room.service, "service_inside": room.service_inside,
        "identity": room.identity, "stages": room.stage_list(), "selected_stage_id": room.selected_stage_id,
        "equipment_markers": room.equipment_marker_list(),
        "stop_car": room.stop_car.wire() if room.stop_car else None,
        "operational_updated_ms": room.operational_updated_ms,
        "stage_updated_ms": room.stage_updated_ms,
        "google_earth": room.google_earth,
        "mileage": room.mileage_payload(), "tracker_online": bool(room.trackers),
    }


async def send_session_points(ws: web.WebSocketResponse, session: SessionRecord, *, message_prefix: str, after_seq: int = 0) -> None:
    points = [p for p in session.points if p.seq > after_seq]
    await send_json(ws, {"type": f"{message_prefix}_begin", "session": session.summary(session.ended_ms is None), "first_available_seq": session.points[0].seq if session.points else 1})
    for offset in range(0, len(points), SYNC_CHUNK_SIZE):
        await send_json(ws, {"type": f"{message_prefix}_points", "session_id": session.id, "points": [p.wire() for p in points[offset:offset + SYNC_CHUNK_SIZE]]})
    await send_json(ws, {"type": f"{message_prefix}_end", "session": session.summary(session.ended_ms is None), "last_seq": session.latest.seq if session.latest else 0})


async def send_sync(ws: web.WebSocketResponse, room: RoomState, request: dict[str, Any]) -> None:
    requested, after = request.get("session_id"), request.get("after_seq", 0)
    if not isinstance(after, int) or after < 0 or requested != room.current.id:
        after = 0
    await send_json(ws, room_state_payload(room))
    await send_session_points(ws, room.current, message_prefix="sync", after_seq=after)


async def handle_tracker_event(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    event_id, kind = safe_id(data.get("event_id")), data.get("kind")
    if event_id is None or kind not in {"crew_sos", "crew_ok", "possible_incident"}:
        await send_json(ws, {"type": "event_delivery", "event_id": data.get("event_id"), "delivered": False, "reason": "invalid_event"})
        return
    existing = room.events.get(event_id)
    if existing:
        await send_json(ws, {"type": "event_delivery", "event_id": event_id, "delivered": True, "duplicate": True, "server_time_ms": now_ms()})
        if existing.acknowledged_ms:
            await send_json(ws, {"type": "team_acknowledgement", "event": existing.wire()})
        return
    event = make_event(room, kind, "crew" if kind != "possible_incident" else "automatic", event_id=event_id, detail=data.get("detail"))
    answered_requests: list[EventRecord] = []
    if kind in {"crew_sos", "crew_ok"}:
        stamp = now_ms()
        for pending in room.events.values():
            if pending.kind == "status_request" and pending.resolved_ms is None:
                pending.resolved_ms = stamp
                answered_requests.append(pending)
        if answered_requests:
            room.persist_operational()
    await send_json(ws, {"type": "event_delivery", "event_id": event_id, "delivered": True, "duplicate": False, "server_time_ms": now_ms()})
    await broadcast(room.viewers, {"type": "event_created", "event": event.wire(), "operational_updated_ms": room.operational_updated_ms})
    for answered in answered_requests:
        await broadcast(room.viewers, {"type": "event_updated", "event": answered.wire(), "action": "crew_response", "operational_updated_ms": room.operational_updated_ms})


async def handle_equipment_marker(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    marker_id = safe_id(data.get("marker_id"))
    marker_kind = str(data.get("kind", "")).lower()
    if marker_id is None or marker_kind not in {"radio", "beacon"}:
        await send_json(ws, {"type": "equipment_marker_delivery", "marker_id": data.get("marker_id"), "delivered": False, "reason": "invalid_marker"})
        return
    existing = room.equipment_markers.get(marker_id)
    if existing:
        await send_json(ws, {"type": "equipment_marker_delivery", "marker_id": marker_id, "delivered": True, "duplicate": True, "marker": existing.wire(), "server_time_ms": now_ms()})
        return
    try:
        marker = EquipmentMarker(
            id=marker_id,
            kind=marker_kind,
            name=marker_kind.upper(),
            lat=bounded_number(data.get("lat"), -90, 90, "marker latitude"),
            lon=bounded_number(data.get("lon"), -180, 180, "marker longitude"),
            accuracy=bounded_number(data.get("accuracy"), 0, 100_000, "marker accuracy"),
            gps_time_ms=max(1, int(data.get("gps_time_ms"))),
            created_ms=max(1, int(data.get("created_ms", now_ms()))),
            updated_ms=now_ms(),
        )
    except (TypeError, ValueError) as exc:
        await send_json(ws, {"type": "equipment_marker_delivery", "marker_id": marker_id, "delivered": False, "reason": str(exc)})
        return
    async with room.lock:
        if len(room.equipment_markers) >= MAX_EQUIPMENT_MARKERS:
            await send_json(ws, {"type": "equipment_marker_delivery", "marker_id": marker_id, "delivered": False, "reason": "equipment marker limit reached"})
            return
        marker.name = room.next_equipment_name(marker_kind)
        room.equipment_markers[marker.id] = marker
        room.equipment_order.append(marker.id)
        room.persist_operational()
    await send_json(ws, {"type": "equipment_marker_delivery", "marker_id": marker_id, "delivered": True, "duplicate": False, "marker": marker.wire(), "server_time_ms": now_ms()})
    await broadcast(room.viewers, {"type": "equipment_markers_updated", "equipment_markers": room.equipment_marker_list(), "operational_updated_ms": room.operational_updated_ms})


async def handle_tracker_message(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    kind = data.get("type")
    if kind == "crew_event":
        await handle_tracker_event(ws, room, data)
        return
    if kind == "equipment_marker":
        await handle_equipment_marker(ws, room, data)
        return
    if kind in {"stop_car_delivery", "stop_car_crew_ack"}:
        if room.stop_car and data.get("command_id") == room.stop_car.id:
            stamp = now_ms()
            if kind == "stop_car_delivery" and room.stop_car.delivered_ms is None:
                room.stop_car.delivered_ms = stamp
            if kind == "stop_car_crew_ack" and room.stop_car.crew_ack_ms is None:
                room.stop_car.crew_ack_ms = stamp
            room.persist_operational()
            await broadcast(room.viewers, {"type": "stop_car_updated", "stop_car": room.stop_car.wire(), "operational_updated_ms": room.operational_updated_ms})
            await send_json(ws, {"type": "stop_car_updated", "stop_car": room.stop_car.wire()})
        return
    if kind != "position":
        await send_json(ws, {"type": "error", "message": "unsupported tracker message"})
        return
    client_id = safe_id(data.get("client_id"))
    if client_id and client_id in room.recent_client_ids:
        sid, seq, accepted, reason = room.recent_client_ids[client_id]
        await send_json(ws, {"type": "position_ack", "client_id": client_id, "accepted": accepted, "reason": f"duplicate_{reason}", "server_time_ms": now_ms(), "session_id": sid, "seq": seq})
        return
    try:
        async with room.lock:
            accepted, reason, point = add_position(room, data)
            summary = room.current.summary(True)
            service_event = evaluate_service(room)
            stage_events = evaluate_stage_proximity(room)
            if client_id:
                room.recent_client_ids[client_id] = (room.current.id, point.seq if point else 0, accepted, reason)
                if len(room.recent_client_ids) > 10_000:
                    room.recent_client_ids.pop(next(iter(room.recent_client_ids)))
    except (ValueError, TypeError) as exc:
        await send_json(ws, {"type": "position_ack", "client_id": client_id, "accepted": False, "reason": str(exc)})
        return
    await send_json(ws, {"type": "position_ack", "client_id": client_id, "accepted": accepted, "reason": reason, "server_time_ms": now_ms(), "session_id": room.current.id, "seq": point.seq if point else 0, "mileage": room.mileage_payload()})
    if accepted and point:
        payload = {"type": "position", "session_id": room.current.id, "point": point.wire(), "session": summary, "last_gps_received_ms": room.last_gps_received_ms, "mileage": room.mileage_payload()}
    else:
        raw = room.last_raw or {}
        payload = {"type": "telemetry", "session_id": room.current.id, "accepted": False, "filter_reason": reason, "last_gps_received_ms": room.last_gps_received_ms, "speed_mps": raw.get("speed_mps"), "accuracy": raw.get("accuracy"), "gps_time_ms": raw.get("gps_time_ms"), "battery_pct": raw.get("battery_pct"), "noise_dbfs": raw.get("noise_dbfs"), "noise_active": raw.get("noise_active"), "accel_g": raw.get("accel_g"), "motion_active": raw.get("motion_active"), "session": summary, "mileage": room.mileage_payload()}
    await broadcast(room.viewers, payload)
    for event in ([service_event] if service_event else []) + stage_events:
        await broadcast(room.viewers, {"type": "event_created", "event": event.wire(), "operational_updated_ms": room.operational_updated_ms})
        await broadcast(room.trackers, {"type": "event_created", "event": event.wire()})


def update_monitoring(room: RoomState, data: dict[str, Any]) -> None:
    updates = data.get("monitoring")
    if not isinstance(updates, dict):
        raise ValueError("monitoring settings required")
    for key in ("noise_enabled", "incident_enabled"):
        if key in updates:
            if not isinstance(updates[key], bool):
                raise ValueError(f"{key} must be boolean")
            room.monitoring[key] = updates[key]
    for key, (low, high) in {"noise_threshold_dbfs": (-100, -5), "noise_duration_ms": (250, 15000), "incident_threshold_g": (1.1, 10), "incident_cooldown_ms": (5000, 300000)}.items():
        if key in updates:
            room.monitoring[key] = bounded_number(updates[key], low, high, key)


def update_service(room: RoomState, data: dict[str, Any]) -> None:
    service = data.get("service")
    if not isinstance(service, dict):
        raise ValueError("service settings required")
    if service.get("clear") is True:
        room.service = dict(DEFAULT_SERVICE)
    else:
        room.service = {
            "lat": bounded_number(service.get("lat"), -90, 90, "service latitude"),
            "lon": bounded_number(service.get("lon"), -180, 180, "service longitude"),
            "diameter_m": bounded_number(service.get("diameter_m", room.service["diameter_m"]), 5, 1000, "service diameter"),
            "confirm_seconds": bounded_number(service.get("confirm_seconds", room.service["confirm_seconds"]), 0, 30, "service confirmation"),
            "hysteresis_m": bounded_number(service.get("hysteresis_m", room.service["hysteresis_m"]), 0, 100, "service hysteresis"),
        }
    room.service_inside = room.service_candidate = None
    room.service_candidate_since_ms = None


def validate_stage(raw: dict[str, Any], filename: str) -> StageRecord:
    coords_raw = raw.get("coords")
    if not isinstance(coords_raw, list) or len(coords_raw) < 2:
        raise ValueError("stage route needs at least two points")
    coords: list[list[float]] = []
    step = max(1, math.ceil(len(coords_raw) / MAX_STAGE_POINTS))
    for item in coords_raw[::step]:
        if not isinstance(item, list) or len(item) < 2:
            continue
        coords.append([bounded_number(item[0], -90, 90, "stage latitude"), bounded_number(item[1], -180, 180, "stage longitude")])
    if len(coords) < 2:
        raise ValueError("stage route is invalid")
    return StageRecord(
        id=new_id("stage"), name=str(raw.get("name") or Path(filename).stem)[:80], filename=filename[:160],
        coords=coords, length_m=route_length_m(coords), visible=bool(raw.get("visible", True)),
        start_enabled=bool(raw.get("start_enabled", True)), start_distance_m=bounded_number(raw.get("start_distance_m", 50), 10, 10_000, "start distance"),
        finish_enabled=bool(raw.get("finish_enabled", True)), finish_distance_m=bounded_number(raw.get("finish_distance_m", 50), 10, 10_000, "finish distance"),
    )


async def handle_event_action(room: RoomState, data: dict[str, Any]) -> None:
    event = room.events.get(safe_id(data.get("event_id")) or "")
    action = data.get("action")
    if event is None or action not in {"acknowledge", "mute", "resolve", "delete_marker", "delete_history"}:
        raise ValueError("invalid event action")
    stamp = now_ms()
    if action == "acknowledge" and event.acknowledged_ms is None:
        event.acknowledged_ms, event.acknowledged_by = stamp, "team"
    elif action == "mute" and event.muted_ms is None:
        event.muted_ms = stamp
    elif action == "resolve" and event.resolved_ms is None:
        event.resolved_ms = stamp
    elif action == "delete_marker":
        event.marker_deleted_ms = event.marker_deleted_ms or stamp
    elif action == "delete_history":
        still_active = (
            (event.kind in {"crew_sos", "possible_incident"} and event.resolved_ms is None)
            or (event.kind == "crew_ok" and event.acknowledged_ms is None)
            or (event.kind == "status_request" and event.resolved_ms is None)
        )
        if still_active:
            raise ValueError("active notifications cannot be deleted from history")
        event.history_deleted_ms = event.history_deleted_ms or stamp
    room.persist_operational()
    payload = {"type": "event_updated", "event": event.wire(), "action": action, "operational_updated_ms": room.operational_updated_ms}
    await broadcast(room.viewers, payload)
    await broadcast(room.trackers, payload)
    if action == "acknowledge":
        await broadcast(room.trackers, {"type": "team_acknowledgement", "event": event.wire()})


async def handle_viewer_message(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    kind = data.get("type")
    try:
        if kind == "sync_request":
            await send_sync(ws, room, data); return
        if kind == "list_sessions":
            await send_json(ws, room_state_payload(room)); return
        if kind == "load_session":
            session = room.find_session(data.get("session_id")) if isinstance(data.get("session_id"), str) else None
            if session is None: raise ValueError("session not found")
            await send_session_points(ws, session, message_prefix="session", after_seq=0); return
        if kind == "zero_trip":
            room.trip_distance_m, room.trip_started_ms = 0.0, now_ms(); room.persist()
        elif kind == "new_session":
            name = str(data.get("name", "")).strip()
            if not name: raise ValueError("session name is required")
            async with room.lock: room.start_new_session(name)
            await broadcast(room.viewers, {**room_state_payload(room), "type": "session_started"})
            await broadcast(room.trackers, {**room_state_payload(room), "type": "session_started"}); return
        elif kind == "event_action":
            await handle_event_action(room, data); return
        elif kind == "clear_notification_history":
            stamp = now_ms()
            changed: list[EventRecord] = []
            skipped = 0
            for event in room.events.values():
                still_active = (
                    (event.kind in {"crew_sos", "possible_incident"} and event.resolved_ms is None)
                    or (event.kind == "crew_ok" and event.acknowledged_ms is None)
                    or (event.kind == "status_request" and event.resolved_ms is None)
                )
                if still_active:
                    skipped += 1
                elif event.history_deleted_ms is None:
                    event.history_deleted_ms = stamp
                    changed.append(event)
            room.persist_operational()
            await broadcast(room.viewers, {
                "type": "notification_history_cleared", "events": [event.wire() for event in changed],
                "skipped_active": skipped, "operational_updated_ms": room.operational_updated_ms,
            }); return
        elif kind == "operational_restore":
            operational = data.get("operational")
            if not isinstance(operational, dict) or not room.restore_operational(operational, restore_stages=False):
                raise ValueError("operational backup is not newer than server state")
            await broadcast(room.viewers, room_state_payload(room))
            if room.stop_car and room.stop_car.resolved_ms is None:
                await broadcast(room.trackers, {"type": "control_message", "control": "stop_car", "stop_car": room.stop_car.wire()})
            return
        elif kind == "stage_restore":
            stage_backup = data.get("stage_backup")
            if not isinstance(stage_backup, dict) or not room.restore_stages(stage_backup):
                raise ValueError("stage backup is not newer than server state")
            await broadcast(room.viewers, {
                "type": "stages_updated", "stages": room.stage_list(),
                "selected_stage_id": room.selected_stage_id,
                "operational_updated_ms": room.operational_updated_ms,
                "stage_updated_ms": room.stage_updated_ms,
            })
            return
        elif kind == "request_status":
            event = make_event(room, "status_request", "team")
            await broadcast(room.viewers, {"type": "event_created", "event": event.wire(), "operational_updated_ms": room.operational_updated_ms})
            await broadcast(room.trackers, {"type": "control_message", "control": "request_status", "event": event.wire()}); return
        elif kind == "monitoring_update":
            update_monitoring(room, data)
            await broadcast(room.viewers, {"type": "monitoring_updated", "monitoring": room.monitoring})
            await broadcast(room.trackers, {"type": "monitoring_updated", "monitoring": room.monitoring}); return
        elif kind == "service_update":
            update_service(room, data)
            await broadcast(room.viewers, {"type": "service_updated", "service": room.service, "service_inside": room.service_inside})
            await broadcast(room.trackers, {"type": "service_updated", "service": room.service, "service_inside": room.service_inside}); return
        elif kind == "identity_update":
            preset = str(data.get("preset", "EE")).upper()
            if preset not in IDENTITY_COLORS: raise ValueError("invalid vehicle preset")
            initials = str(data.get("initials") or preset).upper().strip()[:3]
            if not initials or not initials.isalnum(): raise ValueError("invalid vehicle initials")
            room.identity = {"preset": preset, "initials": initials, "color": IDENTITY_COLORS[preset]}
            await broadcast(room.viewers, {"type": "identity_updated", "identity": room.identity}); return
        elif kind == "google_earth_settings":
            if "trail_visible" in data:
                room.google_earth["trail_visible"] = bool(data.get("trail_visible"))
            if "follow_enabled" in data:
                room.google_earth["follow_enabled"] = bool(data.get("follow_enabled"))
            room.persist_google_earth()
            await broadcast(room.viewers, {"type": "google_earth_updated", "google_earth": room.google_earth}); return
        elif kind == "google_earth_zero_trail":
            room.google_earth["trail_start_session_id"] = room.current.id
            room.google_earth["trail_start_seq"] = (room.current.latest.seq + 1) if room.current.latest else 1
            room.persist_google_earth()
            await broadcast(room.viewers, {"type": "google_earth_updated", "google_earth": room.google_earth}); return
        elif kind == "stages_import":
            selected = data.get("stages")
            if not isinstance(selected, list) or not selected: raise ValueError("select at least one stage")
            if len(room.stages) + len(selected) > MAX_STAGES: raise ValueError("stage limit exceeded")
            filename = str(data.get("filename", "stage"))
            replace_id = safe_id(data.get("replace_id"))
            imported = [validate_stage(item, filename) for item in selected[:MAX_STAGES]]
            if replace_id and replace_id in room.stages:
                idx = room.stage_order.index(replace_id)
                room.stage_order.pop(idx); room.stages.pop(replace_id, None)
                imported = imported[:1]
            for offset, stage in enumerate(imported):
                room.stages[stage.id] = stage
                if replace_id:
                    room.stage_order.insert(idx + offset, stage.id)
                else:
                    room.stage_order.append(stage.id)
            room.selected_stage_id = imported[0].id
            room.touch_stages()
            room.persist_operational()
            await broadcast(room.viewers, {"type": "stages_updated", "stages": room.stage_list(), "selected_stage_id": room.selected_stage_id, "operational_updated_ms": room.operational_updated_ms, "stage_updated_ms": room.stage_updated_ms}); return
        elif kind == "stage_action":
            sid, action = safe_id(data.get("stage_id")), data.get("action")
            stage = room.stages.get(sid or "")
            if stage is None: raise ValueError("stage not found")
            if action == "remove":
                room.stages.pop(stage.id); room.stage_order.remove(stage.id)
                if room.selected_stage_id == stage.id: room.selected_stage_id = room.stage_order[0] if room.stage_order else None
            elif action == "select": room.selected_stage_id = stage.id
            elif action == "visibility": stage.visible = bool(data.get("visible"))
            elif action == "rename":
                name = str(data.get("name", "")).strip()
                if not name: raise ValueError("stage name is required")
                stage.name = name[:80]
            elif action == "proximity":
                stage.start_enabled = bool(data.get("start_enabled"))
                stage.finish_enabled = bool(data.get("finish_enabled"))
                stage.start_distance_m = bounded_number(data.get("start_distance_m"), 10, 10_000, "start distance")
                stage.finish_distance_m = bounded_number(data.get("finish_distance_m"), 10, 10_000, "finish distance")
            else: raise ValueError("invalid stage action")
            room.touch_stages()
            room.persist_operational()
            await broadcast(room.viewers, {"type": "stages_updated", "stages": room.stage_list(), "selected_stage_id": room.selected_stage_id, "operational_updated_ms": room.operational_updated_ms, "stage_updated_ms": room.stage_updated_ms}); return
        elif kind == "equipment_action":
            marker_id, action = safe_id(data.get("marker_id")), data.get("action")
            marker = room.equipment_markers.get(marker_id or "")
            if marker is None or action not in {"rename", "reposition", "delete"}:
                raise ValueError("invalid equipment marker action")
            if action == "rename":
                name = str(data.get("name", "")).strip()
                if not name:
                    raise ValueError("marker name is required")
                marker.name = name[:80]
                marker.updated_ms = now_ms()
            elif action == "reposition":
                marker.lat = bounded_number(data.get("lat"), -90, 90, "marker latitude")
                marker.lon = bounded_number(data.get("lon"), -180, 180, "marker longitude")
                marker.accuracy = 0.0
                marker.updated_ms = now_ms()
            else:
                room.equipment_markers.pop(marker.id, None)
                room.equipment_order = [mid for mid in room.equipment_order if mid != marker.id]
            room.persist_operational()
            await broadcast(room.viewers, {"type": "equipment_markers_updated", "equipment_markers": room.equipment_marker_list(), "operational_updated_ms": room.operational_updated_ms}); return
        elif kind == "stop_car_send":
            if room.stop_car and room.stop_car.resolved_ms is None:
                room.stop_car.sent_ms, room.stop_car.delivered_ms, room.stop_car.crew_ack_ms, room.stop_car.team_ack_ms = now_ms(), None, None, None
                room.stop_car.repeat_count += 1
            else: room.stop_car = StopCarState(id=new_id("stopcar"), sent_ms=now_ms())
            room.persist_operational()
            payload = {"type": "stop_car_updated", "stop_car": room.stop_car.wire(), "operational_updated_ms": room.operational_updated_ms}
            await broadcast(room.viewers, payload)
            await broadcast(room.trackers, {"type": "control_message", "control": "stop_car", "stop_car": room.stop_car.wire()}); return
        elif kind == "stop_car_team_ack":
            if not room.stop_car or data.get("command_id") != room.stop_car.id or not room.stop_car.crew_ack_ms: raise ValueError("crew acknowledgement is required")
            room.stop_car.team_ack_ms = room.stop_car.team_ack_ms or now_ms()
            room.persist_operational()
            payload = {"type": "stop_car_updated", "stop_car": room.stop_car.wire(), "operational_updated_ms": room.operational_updated_ms}
            await broadcast(room.viewers, payload); await broadcast(room.trackers, payload); return
        elif kind == "stop_car_resolve":
            if not room.stop_car or data.get("command_id") != room.stop_car.id: raise ValueError("STOP CAR command not found")
            room.stop_car.resolved_ms = now_ms()
            room.persist_operational()
            payload = {"type": "stop_car_updated", "stop_car": room.stop_car.wire(), "operational_updated_ms": room.operational_updated_ms}
            await broadcast(room.viewers, payload); await broadcast(room.trackers, payload); return
        elif kind == "mileage_record_action":
            action, rid = data.get("action"), safe_id(data.get("record_id"))
            record = next((r for r in room.mileage_records if r.id == rid), None)
            if action in {"rename", "include", "delete"} and record is None: raise ValueError("mileage record not found")
            if action == "rename":
                name = str(data.get("name", "")).strip()
                if not name: raise ValueError("name is required")
                record.name = name[:80]
            elif action == "include": record.included = bool(data.get("included"))
            elif action == "delete": room.mileage_records = [r for r in room.mileage_records if r.id != rid]
            elif action == "select_all":
                for r in room.mileage_records: r.included = bool(data.get("included"))
            else: raise ValueError("invalid mileage action")
            room.persist()
        elif kind == "mileage_restore":
            if not isinstance(data.get("mileage"), dict): raise ValueError("invalid mileage backup")
            room.restore_ledger(data["mileage"]); room.persist()
        elif kind == "mileage_total_reset":
            room.recorded_total_m = room.trip_distance_m = room.current.distance_m = 0.0
            room.current.daily_m.clear(); room.mileage_records.clear(); room.trip_started_ms = now_ms(); room.persist()
        else:
            raise ValueError("unsupported viewer message")
        await broadcast(room.viewers, {"type": "mileage_updated", "mileage": room.mileage_payload()})
        await broadcast(room.trackers, {"type": "mileage_updated", "mileage": room.mileage_payload()})
    except (ValueError, TypeError) as exc:
        await send_json(ws, {"type": "error", "message": str(exc)})


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def kml_candidates(data: bytes, filename: str) -> list[dict[str, Any]]:
    root = ET.fromstring(data)
    result: list[dict[str, Any]] = []
    for placemark in (e for e in root.iter() if local_name(e.tag) == "Placemark"):
        name = next((e.text.strip() for e in placemark.iter() if local_name(e.tag) == "name" and e.text and e.text.strip()), Path(filename).stem)
        for elem in (e for e in placemark.iter() if local_name(e.tag) == "coordinates" and e.text):
            coords = []
            for token in elem.text.split():
                parts = token.split(",")
                if len(parts) >= 2:
                    try: coords.append([float(parts[1]), float(parts[0])])
                    except ValueError: pass
            if len(coords) >= 2: result.append({"name": name, "coords": coords})
    if not result:
        coords = []
        for elem in (e for e in root.iter() if local_name(e.tag) == "coordinates" and e.text):
            for token in elem.text.split():
                parts = token.split(",")
                if len(parts) >= 2:
                    try: coords.append([float(parts[1]), float(parts[0])])
                    except ValueError: pass
        if len(coords) >= 2: result.append({"name": Path(filename).stem, "coords": coords})
    return result


def gpx_candidates(data: bytes, filename: str) -> list[dict[str, Any]]:
    root = ET.fromstring(data)
    result: list[dict[str, Any]] = []
    for parent in (e for e in root.iter() if local_name(e.tag) in {"trk", "rte"}):
        name = next((e.text.strip() for e in parent if local_name(e.tag) == "name" and e.text and e.text.strip()), Path(filename).stem)
        coords = []
        for point in (e for e in parent.iter() if local_name(e.tag) in {"trkpt", "rtept"}):
            try: coords.append([float(point.attrib["lat"]), float(point.attrib["lon"])])
            except (KeyError, ValueError): pass
        if len(coords) >= 2: result.append({"name": name, "coords": coords})
    return result


def parse_stage_upload(data: bytes, filename: str) -> list[dict[str, Any]]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".kml": result = kml_candidates(data, filename)
    elif suffix == ".gpx": result = gpx_candidates(data, filename)
    elif suffix == ".kmz":
        result = []
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = [i for i in archive.infolist() if i.filename.lower().endswith(".kml") and i.file_size <= MAX_STAGE_UPLOAD]
            if sum(i.file_size for i in infos) > MAX_STAGE_UPLOAD * 2: raise ValueError("KMZ contents are too large")
            for info in infos: result.extend(kml_candidates(archive.read(info), Path(info.filename).name))
    else: raise ValueError("use a KML, KMZ or GPX file")
    if not result: raise ValueError("no stage routes were found in the file")
    output = []
    for candidate in result[:MAX_STAGES]:
        coords = candidate["coords"]
        step = max(1, math.ceil(len(coords) / MAX_STAGE_POINTS))
        coords = coords[::step]
        output.append({"name": candidate["name"][:80], "coords": coords, "length_m": round(route_length_m(coords), 2), "point_count": len(coords)})
    return output


async def stage_preview(request: web.Request) -> web.Response:
    room_name = safe_room(request.query.get("room"))
    token = request.headers.get("X-Viewer-Token", "")
    if room_name is None or not hmac.compare_digest(token, VIEWER_TOKEN):
        raise web.HTTPUnauthorized(text="authentication failed")
    reader = await request.multipart()
    field = await reader.next()
    if field is None or field.name != "file" or not field.filename:
        raise web.HTTPBadRequest(text="stage file required")
    data = await field.read(decode=False)
    if len(data) > MAX_STAGE_UPLOAD: raise web.HTTPRequestEntityTooLarge(max_size=MAX_STAGE_UPLOAD, actual_size=len(data))
    try: candidates = parse_stage_upload(data, field.filename)
    except (ValueError, ET.ParseError, zipfile.BadZipFile) as exc: raise web.HTTPBadRequest(text=str(exc)) from exc
    return web.json_response({"filename": Path(field.filename).name, "candidates": candidates})


def viewer_http_room(request: web.Request) -> RoomState:
    room_name = safe_room(request.query.get("room"))
    token = request.headers.get("X-Viewer-Token", "")
    if room_name is None or not hmac.compare_digest(token, VIEWER_TOKEN):
        raise web.HTTPUnauthorized(text="authentication failed")
    return get_room(room_name)


def request_origin(request: web.Request) -> str:
    configured = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        if not re.fullmatch(r"https?://[^\s/]+(?::\d+)?(?:/[^\s]*)?", configured):
            raise web.HTTPInternalServerError(text="PUBLIC_BASE_URL is invalid")
        return configured
    forwarded = request.headers.get("X-Forwarded-Proto", "").lower()
    scheme = forwarded if forwarded in {"http", "https"} else request.scheme
    return f"{scheme}://{request.host}"


def kml_color(css_color: str, alpha: str = "ff") -> str:
    match = re.fullmatch(r"#([0-9a-fA-F]{6})", css_color or "")
    red, green, blue = (match.group(1)[0:2], match.group(1)[2:4], match.group(1)[4:6]) if match else ("e3", "19", "37")
    return f"{alpha}{blue}{green}{red}".lower()


def iso_timestamp(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


def service_polygon(service: dict[str, Any], points: int = 72) -> list[tuple[float, float]]:
    if service.get("lat") is None or service.get("lon") is None:
        return []
    latitude, longitude = float(service["lat"]), float(service["lon"])
    radius = float(service.get("diameter_m", 20.0)) / 2.0
    lat_scale = 111_320.0
    lon_scale = max(1.0, lat_scale * math.cos(math.radians(latitude)))
    coords = []
    for index in range(points + 1):
        angle = 2 * math.pi * index / points
        coords.append((longitude + math.cos(angle) * radius / lon_scale, latitude + math.sin(angle) * radius / lat_scale))
    return coords


VEHICLE_ICON_FONT = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31), "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 1, 14),
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14), "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14), "J": (7, 2, 2, 2, 2, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 25, 21, 19, 17, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 21, 10), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31),
}


def vehicle_icon_png(initials: str, css_color: str, size: int = 64) -> bytes:
    """Build a self-contained PNG marker so Google Earth never depends on a remote icon host."""
    match = re.fullmatch(r"#([0-9a-fA-F]{6})", css_color or "")
    color_hex = match.group(1) if match else "e31937"
    fill = tuple(int(color_hex[index:index + 2], 16) for index in (0, 2, 4))
    pixels = bytearray(size * size * 4)

    def set_pixel(x: int, y: int, rgba: tuple[int, int, int, int]) -> None:
        if 0 <= x < size and 0 <= y < size:
            offset = (y * size + x) * 4
            pixels[offset:offset + 4] = bytes(rgba)

    centre = size // 2
    for y in range(size):
        for x in range(size):
            shadow_distance = (x - (centre + 2)) ** 2 + (y - (centre + 3)) ** 2
            distance = (x - centre) ** 2 + (y - centre) ** 2
            if shadow_distance <= 29 ** 2:
                set_pixel(x, y, (0, 0, 0, 90))
            if distance <= 28 ** 2:
                set_pixel(x, y, (255, 255, 255, 255))
            if distance <= 24 ** 2:
                set_pixel(x, y, (*fill, 255))

    text = "".join(char for char in str(initials).upper()[:3] if char in VEHICLE_ICON_FONT) or "EE"
    scale = 5 if len(text) == 1 else 4 if len(text) == 2 else 3
    spacing = scale
    text_width = len(text) * 5 * scale + (len(text) - 1) * spacing
    x_start = (size - text_width) // 2
    y_start = (size - 7 * scale) // 2
    for char_index, char in enumerate(text):
        char_x = x_start + char_index * (5 * scale + spacing)
        for row_index, row_bits in enumerate(VEHICLE_ICON_FONT[char]):
            for column in range(5):
                if row_bits & (1 << (4 - column)):
                    for dy in range(scale):
                        for dx in range(scale):
                            set_pixel(char_x + column * scale + dx, y_start + row_index * scale + dy, (255, 255, 255, 255))

    raw = b"".join(b"\x00" + bytes(pixels[row * size * 4:(row + 1) * size * 4]) for row in range(size))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!IIBBBBB", size, size, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def point_at_distance(latitude: float, longitude: float, distance_m: float, bearing_degrees: float) -> tuple[float, float]:
    """Return a WGS84-like destination point for the short chase-camera offset."""
    angular_distance = distance_m / 6_371_000.0
    bearing = math.radians(bearing_degrees)
    latitude_radians = math.radians(latitude)
    longitude_radians = math.radians(longitude)
    destination_latitude = math.asin(
        math.sin(latitude_radians) * math.cos(angular_distance)
        + math.cos(latitude_radians) * math.sin(angular_distance) * math.cos(bearing)
    )
    destination_longitude = longitude_radians + math.atan2(
        math.sin(bearing) * math.sin(angular_distance) * math.cos(latitude_radians),
        math.cos(angular_distance) - math.sin(latitude_radians) * math.sin(destination_latitude),
    )
    normalized_longitude = (math.degrees(destination_longitude) + 540.0) % 360.0 - 180.0
    return math.degrees(destination_latitude), normalized_longitude


def google_earth_smoothed_heading(room: RoomState) -> float:
    """Process each accepted GPS point once and return a 4-6 second settling heading.

    Headings below 5 km/h are deliberately ignored. The last reliable heading is
    retained through low-speed movement and GPS loss. Elapsed time is capped at one
    refresh interval so recovery after a long outage cannot snap the camera around.
    """
    if room.google_earth_camera_session_id != room.current.id:
        room.google_earth_camera_session_id = room.current.id
        room.google_earth_camera_last_seq = 0
        room.google_earth_camera_last_point_ms = None

    for point in room.current.points:
        if point.seq <= room.google_earth_camera_last_seq:
            continue
        elapsed_seconds = 0.0
        if room.google_earth_camera_last_point_ms is not None:
            elapsed_seconds = max(0.0, (point.received_ms - room.google_earth_camera_last_point_ms) / 1000.0)
            elapsed_seconds = min(float(GOOGLE_EARTH_REFRESH_SECONDS), elapsed_seconds)
        room.google_earth_camera_last_point_ms = point.received_ms
        room.google_earth_camera_last_seq = point.seq

        reliable = (
            point.heading is not None
            and math.isfinite(point.heading)
            and point.speed_mps is not None
            and point.speed_mps >= GOOGLE_EARTH_CAMERA_MIN_SPEED_MPS
        )
        if not reliable:
            continue
        target = point.heading % 360.0
        if room.google_earth_camera_heading is None:
            room.google_earth_camera_heading = target
            continue
        alpha = 1.0 - math.exp(-elapsed_seconds / GOOGLE_EARTH_CAMERA_HEADING_TAU_SECONDS)
        delta = (target - room.google_earth_camera_heading + 180.0) % 360.0 - 180.0
        room.google_earth_camera_heading = (room.google_earth_camera_heading + delta * alpha) % 360.0

    if room.google_earth_camera_heading is not None:
        return room.google_earth_camera_heading
    latest = room.current.latest
    return (latest.heading % 360.0) if latest and latest.heading is not None else 0.0


def google_earth_camera_kml(room: RoomState) -> str:
    """Return an isolated heading-based chase view, or an empty document when Follow is OFF.

    Google Earth applies a ``LookAt`` view more consistently than a terrain-relative
    ``Camera`` supplied by a refreshing NetworkLink. The look-at point is 1,500 m
    ahead of the vehicle. With the configured range and tilt, the resulting camera
    projects to approximately 300 m behind the vehicle.
    """
    fragments = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
    ]
    latest = room.current.latest
    if latest and room.google_earth.get("follow_enabled"):
        heading = google_earth_smoothed_heading(room)
        target_latitude, target_longitude = point_at_distance(
            latest.lat, latest.lon, GOOGLE_EARTH_CAMERA_FORWARD_M, heading
        )
        fragments.append(
            '<NetworkLinkControl><minRefreshPeriod>1</minRefreshPeriod><LookAt>'
            f'<longitude>{target_longitude:.8f}</longitude><latitude>{target_latitude:.8f}</latitude>'
            f'<altitude>0</altitude><heading>{heading:.1f}</heading>'
            f'<tilt>{GOOGLE_EARTH_CAMERA_TILT_DEGREES:.1f}</tilt>'
            f'<range>{GOOGLE_EARTH_CAMERA_RANGE_M:.1f}</range>'
            '<altitudeMode>relativeToGround</altitudeMode></LookAt></NetworkLinkControl>'
        )
    fragments.append('<Document><name>TGR-WRT Chase Camera</name></Document></kml>')
    return "".join(fragments)


def google_earth_kml(room: RoomState, icon_href: str | None = None) -> str:
    latest = room.current.latest
    identity = room.identity or DEFAULT_IDENTITY
    initials = html.escape(identity.get("initials", "EE"))
    icon_href = html.escape(icon_href or "https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png", quote=True)
    fragments = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
    ]
    fragments.extend([
        '<Document><visibility>1</visibility>',
        f'<name>TGR-WRT Live Vehicle {initials}</name>',
        f'<Style id="vehicle"><IconStyle><scale>{GOOGLE_EARTH_MARKER_SCALE:.2f}</scale><Icon><href>{icon_href}</href></Icon><hotSpot x="0.5" y="0.5" xunits="fraction" yunits="fraction"/></IconStyle><LabelStyle><scale>0</scale></LabelStyle></Style>',
        '<Style id="trail"><LineStyle><color>ff0000ff</color><width>4</width></LineStyle></Style>',
        '<Style id="stage"><LineStyle><color>ffff7600</color><width>5</width></LineStyle></Style>',
        '<Style id="start"><IconStyle><color>ff42b749</color><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/grn-circle.png</href></Icon></IconStyle></Style>',
        '<Style id="finish"><IconStyle><color>ffffffff</color><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/wht-stars.png</href></Icon></IconStyle></Style>',
        '<Style id="service"><LineStyle><color>ff4f9329</color><width>3</width></LineStyle><PolyStyle><color>554f9329</color></PolyStyle></Style>',
    ])
    if latest:
        stamp = iso_timestamp(latest.gps_time_ms or latest.received_ms)
        phone_state = "Phone online" if room.trackers else "Phone offline · last known position"
        description = html.escape(
            f"{phone_state}\nLast GPS: {stamp}\n"
            f"Coordinates: {latest.lat:.6f}, {latest.lon:.6f}\n"
            f"Accuracy: {latest.accuracy:.1f} m"
        )
        fragments.append(
            f'<Placemark id="tgr-wrt-live-vehicle"><name>{initials}</name><visibility>1</visibility>'
            f'<description>{description}</description><styleUrl>#vehicle</styleUrl>'
            f'<ExtendedData><Data name="gps_timestamp"><value>{stamp}</value></Data></ExtendedData>'
            f'<Point id="tgr-wrt-live-vehicle-point"><altitudeMode>clampToGround</altitudeMode>'
            f'<coordinates>{latest.lon:.8f},{latest.lat:.8f},0</coordinates></Point></Placemark>'
        )
    else:
        fragments.append('<Placemark><name>Waiting for GPS</name><description>No accepted GPS position is available yet.</description></Placemark>')

    if room.google_earth.get("trail_visible", True):
        start_seq = 1
        if room.google_earth.get("trail_start_session_id") == room.current.id:
            start_seq = max(1, int(room.google_earth.get("trail_start_seq", 1)))
        points = [point for point in room.current.points if point.seq >= start_seq]
        if len(points) >= 2:
            coordinates = " ".join(f"{point.lon:.8f},{point.lat:.8f},0" for point in points)
            fragments.append(
                '<Placemark><name>Google Earth GPS trail</name><styleUrl>#trail</styleUrl>'
                f'<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{coordinates}</coordinates></LineString></Placemark>'
            )

    stage = room.stages.get(room.selected_stage_id or "")
    if stage and len(stage.coords) >= 2:
        stage_name = html.escape(stage.name)
        stage_coords = " ".join(f"{lon:.8f},{lat:.8f},0" for lat, lon in stage.coords)
        start, finish = stage.coords[0], stage.coords[-1]
        fragments.extend([
            f'<Placemark><name>{stage_name}</name><styleUrl>#stage</styleUrl><LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{stage_coords}</coordinates></LineString></Placemark>',
            f'<Placemark><name>{stage_name} START</name><styleUrl>#start</styleUrl><Point><coordinates>{start[1]:.8f},{start[0]:.8f},0</coordinates></Point></Placemark>',
            f'<Placemark><name>{stage_name} FINISH</name><styleUrl>#finish</styleUrl><Point><coordinates>{finish[1]:.8f},{finish[0]:.8f},0</coordinates></Point></Placemark>',
        ])

    polygon = service_polygon(room.service)
    if polygon:
        coordinates = " ".join(f"{lon:.8f},{lat:.8f},0" for lon, lat in polygon)
        fragments.append(
            '<Placemark><name>SERVICE</name><styleUrl>#service</styleUrl><Polygon><tessellate>1</tessellate>'
            f'<altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing><coordinates>{coordinates}</coordinates>'
            '</LinearRing></outerBoundaryIs></Polygon></Placemark>'
        )
    fragments.append('</Document></kml>')
    return "".join(fragments)


def stage_equipment_kml(room: RoomState) -> str:
    """Build a self-contained stage/equipment KML for the downloadable KMZ."""
    stage = room.stages.get(room.selected_stage_id or "")
    if stage is None or len(stage.coords) < 2:
        raise ValueError("select a stage before exporting KMZ")
    stage_name = html.escape(stage.name)
    stage_coords = " ".join(f"{lon:.8f},{lat:.8f},0" for lat, lon in stage.coords)
    start, finish = stage.coords[0], stage.coords[-1]
    fragments = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
        f'<name>{stage_name} · TGR-WRT equipment</name>',
        '<Style id="stage"><LineStyle><color>ffff7600</color><width>5</width></LineStyle></Style>',
        '<Style id="start"><IconStyle><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/grn-circle.png</href></Icon></IconStyle></Style>',
        '<Style id="finish"><IconStyle><scale>1.1</scale><Icon><href>http://maps.google.com/mapfiles/kml/paddle/wht-stars.png</href></Icon></IconStyle></Style>',
        '<Style id="radio"><IconStyle><scale>0.75</scale><Icon><href>icons/radio.png</href></Icon><hotSpot x="0.5" y="0.5" xunits="fraction" yunits="fraction"/></IconStyle></Style>',
        '<Style id="beacon"><IconStyle><scale>0.75</scale><Icon><href>icons/beacon.png</href></Icon><hotSpot x="0.5" y="0.5" xunits="fraction" yunits="fraction"/></IconStyle></Style>',
        f'<Placemark><name>{stage_name}</name><styleUrl>#stage</styleUrl><LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{stage_coords}</coordinates></LineString></Placemark>',
        f'<Placemark><name>{stage_name} START</name><styleUrl>#start</styleUrl><Point><coordinates>{start[1]:.8f},{start[0]:.8f},0</coordinates></Point></Placemark>',
        f'<Placemark><name>{stage_name} FINISH</name><styleUrl>#finish</styleUrl><Point><coordinates>{finish[1]:.8f},{finish[0]:.8f},0</coordinates></Point></Placemark>',
        '<Folder><name>RADIO and BEACON locations</name>',
    ]
    for marker in room.equipment_marker_list():
        name = html.escape(marker["name"])
        stamp = iso_timestamp(int(marker["gps_time_ms"]))
        description = html.escape(
            f"Type: {marker['kind'].upper()}\nRecorded: {stamp}\n"
            f"GPS accuracy: {float(marker['accuracy']):.1f} m\n"
            f"Coordinates: {float(marker['lat']):.6f}, {float(marker['lon']):.6f}"
        )
        fragments.append(
            f'<Placemark><name>{name}</name><description>{description}</description>'
            f'<styleUrl>#{marker["kind"]}</styleUrl><Point><altitudeMode>clampToGround</altitudeMode>'
            f'<coordinates>{float(marker["lon"]):.8f},{float(marker["lat"]):.8f},0</coordinates></Point></Placemark>'
        )
    fragments.append('</Folder></Document></kml>')
    return "".join(fragments)


async def equipment_export_kmz(request: web.Request) -> web.Response:
    room = viewer_http_room(request)
    try:
        kml = stage_equipment_kml(room)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("doc.kml", kml)
        archive.writestr("icons/radio.png", vehicle_icon_png("R", "#1687d9"))
        archive.writestr("icons/beacon.png", vehicle_icon_png("B", "#f2b600"))
    stage = room.stages.get(room.selected_stage_id or "")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", stage.name if stage else "stage").strip("-") or "stage"
    response = web.Response(body=output.getvalue(), content_type="application/vnd.google-earth.kmz")
    response.headers["Content-Disposition"] = f'attachment; filename="{safe_name}-equipment.kmz"'
    return response


async def google_earth_shares(request: web.Request) -> web.Response:
    room = viewer_http_room(request)
    if request.method == "GET":
        return web.json_response({"shares": GOOGLE_EARTH_STORE.list_shares(room.name)})
    try:
        data = await request.json()
    except (json.JSONDecodeError, TypeError):
        data = {}
    label = str(data.get("label") or "Google Earth viewer").strip()[:80]
    if not label:
        raise web.HTTPBadRequest(text="share label is required")
    try:
        share, token = GOOGLE_EARTH_STORE.create_share(room.name, label)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    except RuntimeError as exc:
        raise web.HTTPServiceUnavailable(text=str(exc)) from exc
    share["download_url"] = f"/api/google-earth/network-link.kml?room={quote(room.name)}&key={quote(token)}"
    return web.json_response({"share": share}, status=201)


async def google_earth_revoke(request: web.Request) -> web.Response:
    room = viewer_http_room(request)
    share_id = safe_id(request.match_info.get("share_id"))
    if share_id is None or not GOOGLE_EARTH_STORE.revoke_share(room.name, share_id):
        raise web.HTTPNotFound(text="active share not found")
    return web.json_response({"revoked": True, "id": share_id})


def google_earth_shared_room(request: web.Request) -> tuple[RoomState, str]:
    room_name = safe_room(request.query.get("room"))
    token = request.query.get("key", "")
    if room_name is None or not GOOGLE_EARTH_STORE.authenticate(room_name, token):
        raise web.HTTPUnauthorized(text="Google Earth sharing link is invalid or revoked")
    return get_room(room_name), token


async def google_earth_network_link(request: web.Request) -> web.Response:
    room, token = google_earth_shared_room(request)
    live_href = html.escape(
        f"{request_origin(request)}/api/google-earth/live.kml?room={quote(room.name)}&key={quote(token)}",
        quote=True,
    )
    camera_href = html.escape(
        f"{request_origin(request)}/api/google-earth/camera.kml?room={quote(room.name)}&key={quote(token)}",
        quote=True,
    )
    name = html.escape(f"TGR-WRT Live {room.identity.get('initials', 'EE')}")
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
        f'<name>{name}</name><NetworkLink id="tgr-wrt-live-content"><name>{name}</name><visibility>1</visibility><open>1</open>'
        '<refreshVisibility>0</refreshVisibility><flyToView>0</flyToView><Link>'
        f'<href>{live_href}</href><refreshMode>onInterval</refreshMode><refreshInterval>{GOOGLE_EARTH_REFRESH_SECONDS}</refreshInterval>'
        '<viewRefreshMode>never</viewRefreshMode>'
        '</Link></NetworkLink>'
        '<NetworkLink id="tgr-wrt-chase-camera"><name>TGR-WRT Chase Camera</name><visibility>1</visibility><open>0</open>'
        '<refreshVisibility>0</refreshVisibility><flyToView>1</flyToView><Link>'
        f'<href>{camera_href}</href><refreshMode>onInterval</refreshMode><refreshInterval>{GOOGLE_EARTH_REFRESH_SECONDS}</refreshInterval>'
        '<viewRefreshMode>never</viewRefreshMode>'
        '</Link></NetworkLink></Document></kml>'
    )
    response = web.Response(text=content, content_type="application/vnd.google-earth.kml+xml")
    response.headers["Content-Disposition"] = 'attachment; filename="TGR-WRT-Live.kml"'
    return response


async def google_earth_live(request: web.Request) -> web.Response:
    room, token = google_earth_shared_room(request)
    icon_href = (
        f"{request_origin(request)}/api/google-earth/vehicle-icon.png?"
        f"room={quote(room.name)}&key={quote(token)}"
    )
    return web.Response(text=google_earth_kml(room, icon_href), content_type="application/vnd.google-earth.kml+xml")


async def google_earth_camera(request: web.Request) -> web.Response:
    room, _ = google_earth_shared_room(request)
    return web.Response(text=google_earth_camera_kml(room), content_type="application/vnd.google-earth.kml+xml")


async def google_earth_vehicle_icon(request: web.Request) -> web.Response:
    room, _ = google_earth_shared_room(request)
    identity = room.identity or DEFAULT_IDENTITY
    image = vehicle_icon_png(identity.get("initials", "EE"), identity.get("color", "#e31937"))
    return web.Response(body=image, content_type="image/png")


async def websocket_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=15, autoping=True, max_msg_size=8 * 1024 * 1024)
    await ws.prepare(request)
    room = None; role = None
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=15)
        if first.type != WSMsgType.TEXT: raise ValueError("authentication required")
        auth = json.loads(first.data)
        room_name, role, token = safe_room(auth.get("room")), auth.get("role"), auth.get("token")
        expected = TRACKER_TOKEN if role == "tracker" else VIEWER_TOKEN
        if auth.get("type") != "auth" or room_name is None or role not in {"tracker", "viewer"} or not isinstance(token, str) or not hmac.compare_digest(token, expected):
            await ws.close(code=4003, message=b"authentication failed"); return ws
        room = get_room(room_name)
        sockets = room.trackers if role == "tracker" else room.viewers
        sockets.add(ws)
        await send_json(ws, {"type": "auth_ok", "role": role, "room": room.name, "session_id": room.current.id, "heartbeat_seconds": HEARTBEAT_SECONDS, "server_time_ms": now_ms()})
        await send_json(ws, room_state_payload(room))
        if role == "tracker":
            await broadcast(room.viewers, {"type": "tracker_status", "online": True, "server_time_ms": now_ms()})
            if room.stop_car and room.stop_car.resolved_ms is None:
                await send_json(ws, {"type": "control_message", "control": "stop_car", "stop_car": room.stop_car.wire()})
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try: data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_json(ws, {"type": "error", "message": "invalid JSON"}); continue
                if data.get("type") == "heartbeat": await send_json(ws, {"type": "heartbeat_ack", "client_time_ms": data.get("client_time_ms"), "server_time_ms": now_ms()})
                elif role == "tracker": await handle_tracker_message(ws, room, data)
                else: await handle_viewer_message(ws, room, data)
            elif message.type in {WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED}: break
    except (asyncio.TimeoutError, ValueError, json.JSONDecodeError):
        if not ws.closed: await ws.close(code=4001, message=b"authentication error")
    finally:
        if room is not None and role is not None:
            sockets = room.trackers if role == "tracker" else room.viewers
            sockets.discard(ws)
            if role == "tracker" and not room.trackers:
                await broadcast(room.viewers, {"type": "tracker_status", "online": False, "server_time_ms": now_ms()})
    return ws


@web.middleware
async def security_headers(request: web.Request, handler: Any) -> web.StreamResponse:
    response = await handler(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), microphone=(self), accelerometer=(self), gyroscope=(self), screen-wake-lock=(self)"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://unpkg.com; style-src 'self' 'unsafe-inline' https://unpkg.com; "
        "img-src 'self' data: https://api.maptiler.com; connect-src 'self' ws: wss: https://api.maptiler.com https://unpkg.com; "
        "font-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    if request.path.endswith((".html", ".js", ".css", ".svg", ".kml")) or request.path == "/" or request.path.startswith("/api/google-earth/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    if request.path.startswith("/api/google-earth/"):
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True, "version": "4.4.1", "rooms": len(ROOMS), "mileage_store": MILEAGE_STORE.available, "operational_store": OPERATIONAL_STORE.available, "google_earth_store": GOOGLE_EARTH_STORE.available, "time_ms": now_ms()})


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(PUBLIC_DIR / "index.html")


def create_app() -> web.Application:
    app = web.Application(middlewares=[security_headers], client_max_size=MAX_STAGE_UPLOAD + 1024)
    app.router.add_get("/healthz", health)
    app.router.add_post("/api/stages/preview", stage_preview)
    app.router.add_get("/api/equipment/export.kmz", equipment_export_kmz)
    app.router.add_get("/api/google-earth/shares", google_earth_shares)
    app.router.add_post("/api/google-earth/shares", google_earth_shares)
    app.router.add_delete("/api/google-earth/shares/{share_id}", google_earth_revoke)
    app.router.add_get("/api/google-earth/network-link.kml", google_earth_network_link)
    app.router.add_get("/api/google-earth/live.kml", google_earth_live)
    app.router.add_get("/api/google-earth/camera.kml", google_earth_camera)
    app.router.add_get("/api/google-earth/vehicle-icon.png", google_earth_vehicle_icon)
    app.router.add_get("/ws", websocket_handler)
    app.router.add_get("/", index)
    app.router.add_static("/", PUBLIC_DIR, show_index=False)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
