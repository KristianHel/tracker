"""TGR-WRT Vehicle Status V3.1.

In-memory rally vehicle telemetry relay built on aiohttp WebSockets.
Route history, events, service configuration and acknowledgements are intentionally
non-persistent and disappear whenever the service restarts.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import math
import os
import re
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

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
SYNC_CHUNK_SIZE = 250
HEARTBEAT_SECONDS = 10
ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def now_ms() -> int:
    return int(time.time() * 1000)


def new_session_id() -> str:
    return f"session-{now_ms()}-{uuid.uuid4().hex[:8]}"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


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
    id: str = field(default_factory=new_session_id)
    started_ms: int = field(default_factory=now_ms)
    ended_ms: int | None = None
    points: deque[TrackPoint] = field(default_factory=lambda: deque(maxlen=HISTORY_LIMIT))
    next_seq: int = 1
    distance_m: float = 0.0
    max_speed_mps: float = 0.0

    @property
    def latest(self) -> TrackPoint | None:
        return self.points[-1] if self.points else None

    def summary(self, current: bool = False) -> dict[str, Any]:
        end_ms = self.ended_ms or (self.latest.received_ms if self.latest else now_ms())
        return {
            "id": self.id,
            "started_ms": self.started_ms,
            "ended_ms": self.ended_ms,
            "duration_ms": max(0, end_ms - self.started_ms),
            "point_count": len(self.points),
            "distance_m": round(self.distance_m, 2),
            "max_speed_mps": round(self.max_speed_mps, 3),
            "current": current,
        }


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

    def wire(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_MONITORING = {
    "noise_enabled": False,
    "noise_threshold_dbfs": -28.0,
    "noise_duration_ms": 1500,
    "incident_enabled": True,
    "incident_threshold_g": 2.5,
    "incident_cooldown_ms": 30000,
}

DEFAULT_SERVICE = {
    "lat": None,
    "lon": None,
    "diameter_m": 20.0,
    "confirm_seconds": 3.0,
    "hysteresis_m": 5.0,
}

VEHICLE_PRESETS = {
    "EE": {"initials": "EE", "color": "#e31937", "text_color": "#ffffff"},
    "OS": {"initials": "OS", "color": "#00a9e0", "text_color": "#ffffff"},
    "SP": {"initials": "SP", "color": "#7030a0", "text_color": "#ffffff"},
    "TK": {"initials": "TK", "color": "#00a651", "text_color": "#ffffff"},
    "OI": {"initials": "OI", "color": "#f6b800", "text_color": "#111111"},
    "KR": {"initials": "KR", "color": "#000000", "text_color": "#ffffff"},
    "CUSTOM": {"initials": "CAR", "color": "#6b7280", "text_color": "#ffffff"},
}


def default_vehicle_identity() -> dict[str, str]:
    return {"preset": "EE", **VEHICLE_PRESETS["EE"]}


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
    vehicle_identity: dict[str, str] = field(default_factory=default_vehicle_identity)
    service_inside: bool | None = None
    service_candidate: bool | None = None
    service_candidate_since_ms: int | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def session_summaries(self) -> list[dict[str, Any]]:
        previous = [session.summary(False) for session in reversed(self.history)]
        return [self.current.summary(True), *previous]

    def find_session(self, session_id: str) -> SessionRecord | None:
        if self.current.id == session_id:
            return self.current
        return next((item for item in self.history if item.id == session_id), None)

    def start_new_session(self) -> SessionRecord:
        old = self.current
        if old.points:
            old.ended_ms = now_ms()
            self.history.append(old)
        self.current = SessionRecord()
        self.last_raw = None
        self.last_gps_received_ms = None
        return self.current

    def add_event(self, event: EventRecord) -> None:
        self.events[event.id] = event
        self.event_order.append(event.id)
        while len(self.event_order) > EVENT_LIMIT:
            old_id = self.event_order.popleft()
            self.events.pop(old_id, None)

    def event_list(self) -> list[dict[str, Any]]:
        return [self.events[event_id].wire() for event_id in reversed(self.event_order) if event_id in self.events]


ROOMS: dict[str, RoomState] = {}


def get_room(name: str) -> RoomState:
    return ROOMS.setdefault(name, RoomState(name=name))


def safe_room(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    room = value.strip()
    if not room or len(room) > 64 or not all(ch.isalnum() or ch in "-_." for ch in room):
        return None
    return room


def safe_id(value: Any) -> str | None:
    return value if isinstance(value, str) and ID_PATTERN.fullmatch(value) else None


def normalize_position(payload: dict[str, Any], received_ms: int) -> dict[str, Any]:
    lat = finite_number(payload.get("lat"))
    lon = finite_number(payload.get("lon"))
    accuracy = finite_number(payload.get("accuracy"))
    speed = finite_number(payload.get("speed_mps"), optional=True)
    heading = finite_number(payload.get("heading"), optional=True)
    altitude = finite_number(payload.get("altitude"), optional=True)
    gps_time = finite_number(payload.get("gps_time_ms"), optional=True)
    battery = finite_number(payload.get("battery_pct"), optional=True)
    noise = finite_number(payload.get("noise_dbfs"), optional=True)
    accel = finite_number(payload.get("accel_g"), optional=True)

    assert lat is not None and lon is not None and accuracy is not None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("coordinates are out of range")
    if not 0 <= accuracy <= 10_000:
        raise ValueError("accuracy is out of range")
    if speed is not None and speed < 0:
        speed = 0.0
    if heading is not None:
        heading %= 360
    if battery is not None and not 0 <= battery <= 100:
        battery = None
    if noise is not None and not -160 <= noise <= 20:
        noise = None
    if accel is not None and not 0 <= accel <= 50:
        accel = None

    return {
        "lat": lat,
        "lon": lon,
        "accuracy": accuracy,
        "speed_mps": speed,
        "heading": heading,
        "altitude": altitude,
        "gps_time_ms": int(gps_time if gps_time is not None else received_ms),
        "received_ms": received_ms,
        "battery_pct": battery,
        "noise_dbfs": noise,
        "noise_active": payload.get("noise_active") if isinstance(payload.get("noise_active"), bool) else None,
        "accel_g": accel,
        "motion_active": payload.get("motion_active") if isinstance(payload.get("motion_active"), bool) else None,
    }


def add_position(room: RoomState, payload: dict[str, Any]) -> tuple[bool, str, TrackPoint | None]:
    """Validate/filter a GPS update while preserving freshness and telemetry."""
    received = now_ms()
    raw = normalize_position(payload, received)
    room.last_gps_received_ms = received
    room.last_raw = raw

    if raw["accuracy"] > MAX_ACCURACY_M:
        return False, "poor_accuracy", room.current.latest

    previous = room.current.latest
    if previous is not None:
        distance = haversine_m(previous.lat, previous.lon, raw["lat"], raw["lon"])
        reported_speed = raw["speed_mps"] or 0.0
        stationary_radius = max(3.0, min(12.0, raw["accuracy"] * 0.65))
        if distance < stationary_radius and reported_speed < STATIONARY_SPEED_MPS:
            return False, "stationary_drift", previous
        elapsed_s = max(0.25, (received - previous.received_ms) / 1000)
        implied_speed = distance / elapsed_s
        jump_floor = max(100.0, previous.accuracy + raw["accuracy"])
        if distance > jump_floor and implied_speed > MAX_PLAUSIBLE_SPEED_MPS:
            return False, "implausible_jump", previous
    else:
        distance = 0.0

    session = room.current
    point = TrackPoint(seq=session.next_seq, **raw)
    session.next_seq += 1
    session.points.append(point)
    session.distance_m += distance
    session.max_speed_mps = max(session.max_speed_mps, point.speed_mps or 0.0)
    return True, "accepted", point


def event_snapshot(room: RoomState) -> dict[str, float | None]:
    raw = room.last_raw or {}
    return {
        "lat": raw.get("lat"),
        "lon": raw.get("lon"),
        "speed_mps": raw.get("speed_mps"),
    }


def make_event(room: RoomState, kind: str, source: str, *, event_id: str | None = None, detail: str | None = None) -> EventRecord:
    snapshot = event_snapshot(room)
    event = EventRecord(
        id=event_id or f"{kind}-{now_ms()}-{uuid.uuid4().hex[:8]}",
        kind=kind,
        created_ms=now_ms(),
        source=source,
        lat=snapshot["lat"],
        lon=snapshot["lon"],
        speed_mps=snapshot["speed_mps"],
        detail=(detail[:200] if isinstance(detail, str) else None),
        delivered_ms=now_ms(),
    )
    room.add_event(event)
    return event


def evaluate_service(room: RoomState) -> EventRecord | None:
    raw = room.last_raw
    cfg = room.service
    if raw is None or cfg.get("lat") is None or cfg.get("lon") is None:
        return None
    distance = haversine_m(raw["lat"], raw["lon"], cfg["lat"], cfg["lon"])
    radius = cfg["diameter_m"] / 2
    hysteresis = cfg["hysteresis_m"]
    if room.service_inside is True:
        observed = distance <= radius + hysteresis
    elif room.service_inside is False:
        observed = distance < max(0.5, radius - hysteresis)
    else:
        observed = distance <= radius

    stamp = now_ms()
    if observed != room.service_candidate:
        room.service_candidate = observed
        room.service_candidate_since_ms = stamp
        return None
    confirmed_for = stamp - (room.service_candidate_since_ms or stamp)
    if confirmed_for < int(cfg["confirm_seconds"] * 1000):
        return None
    if room.service_inside is None:
        room.service_inside = observed
        return None
    if observed == room.service_inside:
        return None
    room.service_inside = observed
    return make_event(room, "service_arrival" if observed else "service_departure", "server")


async def send_json(ws: web.WebSocketResponse, payload: dict[str, Any]) -> bool:
    if ws.closed:
        return False
    try:
        await ws.send_str(json.dumps(payload, separators=(",", ":")))
        return True
    except (ConnectionError, RuntimeError):
        return False


async def broadcast(sockets: set[web.WebSocketResponse], payload: dict[str, Any]) -> None:
    targets = list(sockets)
    if not targets:
        return
    results = await asyncio.gather(*(send_json(ws, payload) for ws in targets), return_exceptions=True)
    for ws, result in zip(targets, results):
        if result is False or isinstance(result, Exception):
            sockets.discard(ws)


def room_state_payload(room: RoomState) -> dict[str, Any]:
    return {
        "type": "room_state",
        "server_time_ms": now_ms(),
        "session": room.current.summary(True),
        "sessions": room.session_summaries(),
        "tracker_online": bool(room.trackers),
        "last_gps_received_ms": room.last_gps_received_ms,
        "latest": room.current.latest.wire() if room.current.latest else room.last_raw,
        "events": room.event_list(),
        "monitoring": room.monitoring,
        "service": room.service,
        "service_inside": room.service_inside,
        "vehicle_identity": room.vehicle_identity,
    }


async def send_session_points(ws: web.WebSocketResponse, session: SessionRecord, *, message_prefix: str, after_seq: int = 0) -> None:
    points = [point for point in session.points if point.seq > after_seq]
    first_available = session.points[0].seq if session.points else 1
    await send_json(ws, {
        "type": f"{message_prefix}_begin",
        "session": session.summary(session.ended_ms is None),
        "after_seq": after_seq,
        "truncated": bool(after_seq and after_seq < first_available - 1),
        "point_count": len(points),
    })
    for index in range(0, len(points), SYNC_CHUNK_SIZE):
        await send_json(ws, {
            "type": f"{message_prefix}_points",
            "session_id": session.id,
            "points": [point.wire() for point in points[index:index + SYNC_CHUNK_SIZE]],
        })
    await send_json(ws, {
        "type": f"{message_prefix}_end",
        "session": session.summary(session.ended_ms is None),
        "last_seq": session.latest.seq if session.latest else 0,
    })


async def send_sync(ws: web.WebSocketResponse, room: RoomState, request: dict[str, Any]) -> None:
    requested_session = request.get("session_id")
    after_seq = request.get("after_seq", 0)
    if not isinstance(after_seq, int) or after_seq < 0 or requested_session != room.current.id:
        after_seq = 0
    await send_json(ws, room_state_payload(room))
    await send_session_points(ws, room.current, message_prefix="sync", after_seq=after_seq)


async def handle_tracker_event(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    event_id = safe_id(data.get("event_id"))
    kind = data.get("kind")
    allowed = {"crew_sos", "crew_ok", "possible_incident"}
    if event_id is None or kind not in allowed:
        await send_json(ws, {"type": "event_delivery", "event_id": data.get("event_id"), "delivered": False, "reason": "invalid_event"})
        return
    existing = room.events.get(event_id)
    if existing is not None:
        await send_json(ws, {"type": "event_delivery", "event_id": event_id, "delivered": True, "duplicate": True, "server_time_ms": now_ms()})
        if existing.acknowledged_ms:
            await send_json(ws, {"type": "team_acknowledgement", "event": existing.wire()})
        return
    event = make_event(room, kind, "crew" if kind != "possible_incident" else "automatic", event_id=event_id, detail=data.get("detail"))
    await send_json(ws, {"type": "event_delivery", "event_id": event_id, "delivered": True, "duplicate": False, "server_time_ms": now_ms()})
    await broadcast(room.viewers, {"type": "event_created", "event": event.wire()})
    if kind in {"crew_sos", "crew_ok"}:
        asyncio.create_task(clear_answered_status_requests(room, event))


async def clear_answered_status_requests(room: RoomState, response: EventRecord) -> None:
    """Clear outstanding team status requests shortly after a crew response."""
    await asyncio.sleep(2)
    updates: list[EventRecord] = []
    async with room.lock:
        stamp = now_ms()
        for event in room.events.values():
            if event.kind == "status_request" and event.resolved_ms is None and event.created_ms <= response.created_ms:
                event.resolved_ms = stamp
                event.detail = f"Answered by {'SOS' if response.kind == 'crew_sos' else 'CREW OK'}"
                updates.append(event)
    for event in updates:
        payload = {"type": "event_updated", "event": event.wire(), "action": "answered"}
        await broadcast(room.viewers, payload)
        await broadcast(room.trackers, payload)


async def handle_tracker_message(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    kind = data.get("type")
    if kind == "crew_event":
        await handle_tracker_event(ws, room, data)
        return
    if kind != "position":
        await send_json(ws, {"type": "error", "message": "unsupported tracker message"})
        return

    client_id = safe_id(data.get("client_id"))
    if client_id and client_id in room.recent_client_ids:
        old_session_id, old_seq, old_accepted, old_reason = room.recent_client_ids[client_id]
        await send_json(ws, {
            "type": "position_ack", "client_id": client_id, "accepted": old_accepted,
            "reason": f"duplicate_{old_reason}", "server_time_ms": now_ms(),
            "session_id": old_session_id, "seq": old_seq,
        })
        return
    try:
        async with room.lock:
            accepted, reason, point = add_position(room, data)
            session_summary = room.current.summary(True)
            service_event = evaluate_service(room)
            if client_id:
                room.recent_client_ids[client_id] = (room.current.id, point.seq if point else 0, accepted, reason)
                if len(room.recent_client_ids) > 10_000:
                    room.recent_client_ids.pop(next(iter(room.recent_client_ids)))
    except (ValueError, TypeError) as exc:
        await send_json(ws, {"type": "position_ack", "client_id": client_id, "accepted": False, "reason": str(exc)})
        return

    await send_json(ws, {
        "type": "position_ack", "client_id": client_id, "accepted": accepted, "reason": reason,
        "server_time_ms": now_ms(), "session_id": room.current.id, "seq": point.seq if point else 0,
    })
    if accepted and point is not None:
        payload = {"type": "position", "session_id": room.current.id, "point": point.wire(), "session": session_summary, "last_gps_received_ms": room.last_gps_received_ms}
    else:
        raw = room.last_raw or {}
        payload = {
            "type": "telemetry", "session_id": room.current.id, "accepted": False,
            "filter_reason": reason, "last_gps_received_ms": room.last_gps_received_ms,
            "speed_mps": raw.get("speed_mps"), "accuracy": raw.get("accuracy"),
            "gps_time_ms": raw.get("gps_time_ms"), "battery_pct": raw.get("battery_pct"),
            "noise_dbfs": raw.get("noise_dbfs"), "noise_active": raw.get("noise_active"),
            "accel_g": raw.get("accel_g"), "motion_active": raw.get("motion_active"),
            "session": session_summary,
        }
    await broadcast(room.viewers, payload)
    if service_event:
        await broadcast(room.viewers, {"type": "event_created", "event": service_event.wire()})
        await broadcast(room.trackers, {"type": "event_created", "event": service_event.wire()})


def update_monitoring(room: RoomState, data: dict[str, Any]) -> None:
    current = room.monitoring
    updates = data.get("monitoring")
    if not isinstance(updates, dict):
        raise ValueError("monitoring settings required")
    for key in ("noise_enabled", "incident_enabled"):
        if key in updates:
            if not isinstance(updates[key], bool):
                raise ValueError(f"{key} must be boolean")
            current[key] = updates[key]
    bounds = {
        "noise_threshold_dbfs": (-100, -5),
        "noise_duration_ms": (250, 15000),
        "incident_threshold_g": (1.1, 10),
        "incident_cooldown_ms": (5000, 300000),
    }
    for key, (low, high) in bounds.items():
        if key in updates:
            current[key] = bounded_number(updates[key], low, high, key)


def update_service(room: RoomState, data: dict[str, Any]) -> None:
    service = data.get("service")
    if not isinstance(service, dict):
        raise ValueError("service settings required")
    if service.get("clear") is True:
        room.service = dict(DEFAULT_SERVICE)
    else:
        lat = bounded_number(service.get("lat"), -90, 90, "service latitude")
        lon = bounded_number(service.get("lon"), -180, 180, "service longitude")
        room.service = {
            "lat": lat,
            "lon": lon,
            "diameter_m": bounded_number(service.get("diameter_m", room.service["diameter_m"]), 5, 1000, "service diameter"),
            "confirm_seconds": bounded_number(service.get("confirm_seconds", room.service["confirm_seconds"]), 0, 30, "service confirmation"),
            "hysteresis_m": bounded_number(service.get("hysteresis_m", room.service["hysteresis_m"]), 0, 100, "service hysteresis"),
        }
    room.service_inside = None
    room.service_candidate = None
    room.service_candidate_since_ms = None


def update_vehicle_identity(room: RoomState, data: dict[str, Any]) -> None:
    identity = data.get("vehicle_identity")
    if not isinstance(identity, dict):
        raise ValueError("vehicle identity required")
    preset = str(identity.get("preset", "")).upper()
    if preset not in VEHICLE_PRESETS:
        raise ValueError("unknown vehicle identity preset")
    next_identity = {"preset": preset, **VEHICLE_PRESETS[preset]}
    if preset == "CUSTOM":
        initials = str(identity.get("initials", "")).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,4}", initials):
            raise ValueError("custom initials must be 1-4 letters or numbers")
        next_identity["initials"] = initials
    room.vehicle_identity = next_identity


async def handle_event_action(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    event_id = safe_id(data.get("event_id"))
    action = data.get("action")
    event = room.events.get(event_id or "")
    if event is None or action not in {"acknowledge", "mute", "resolve", "delete_marker"}:
        await send_json(ws, {"type": "error", "message": "invalid event action"})
        return
    stamp = now_ms()
    if action == "acknowledge" and event.acknowledged_ms is None:
        event.acknowledged_ms = stamp
        event.acknowledged_by = "team"
    elif action == "mute" and event.muted_ms is None:
        event.muted_ms = stamp
    elif action == "resolve" and event.resolved_ms is None:
        event.resolved_ms = stamp
    elif action == "delete_marker":
        if event.kind not in {"crew_sos", "possible_incident"}:
            await send_json(ws, {"type": "error", "message": "this event has no incident marker"})
            return
        if event.marker_deleted_ms is None:
            event.marker_deleted_ms = stamp
    payload = {"type": "event_updated", "event": event.wire(), "action": action}
    await broadcast(room.viewers, payload)
    await broadcast(room.trackers, payload)
    if action == "acknowledge":
        await broadcast(room.trackers, {"type": "team_acknowledgement", "event": event.wire()})


async def handle_viewer_message(ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]) -> None:
    kind = data.get("type")
    if kind == "sync_request":
        await send_sync(ws, room, data)
    elif kind == "list_sessions":
        await send_json(ws, room_state_payload(room))
    elif kind == "load_session":
        session_id = data.get("session_id")
        session = room.find_session(session_id) if isinstance(session_id, str) else None
        if session is None:
            await send_json(ws, {"type": "error", "message": "session not found"})
        else:
            await send_session_points(ws, session, message_prefix="session", after_seq=0)
    elif kind == "new_session":
        async with room.lock:
            room.start_new_session()
            payload = room_state_payload(room)
        await broadcast(room.viewers, {**payload, "type": "session_started"})
        await broadcast(room.trackers, {**payload, "type": "session_started"})
    elif kind == "event_action":
        await handle_event_action(ws, room, data)
    elif kind == "request_status":
        event = make_event(room, "status_request", "team")
        await broadcast(room.viewers, {"type": "event_created", "event": event.wire()})
        await broadcast(room.trackers, {"type": "control_message", "control": "request_status", "event": event.wire()})
    elif kind == "monitoring_update":
        try:
            update_monitoring(room, data)
        except ValueError as exc:
            await send_json(ws, {"type": "error", "message": str(exc)})
            return
        payload = {"type": "monitoring_updated", "monitoring": room.monitoring}
        await broadcast(room.viewers, payload)
        await broadcast(room.trackers, payload)
    elif kind == "service_update":
        try:
            update_service(room, data)
        except ValueError as exc:
            await send_json(ws, {"type": "error", "message": str(exc)})
            return
        payload = {"type": "service_updated", "service": room.service, "service_inside": room.service_inside}
        await broadcast(room.viewers, payload)
        await broadcast(room.trackers, payload)
    elif kind == "vehicle_identity_update":
        try:
            update_vehicle_identity(room, data)
        except ValueError as exc:
            await send_json(ws, {"type": "error", "message": str(exc)})
            return
        payload = {"type": "vehicle_identity_updated", "vehicle_identity": room.vehicle_identity}
        await broadcast(room.viewers, payload)
        await broadcast(room.trackers, payload)
    else:
        await send_json(ws, {"type": "error", "message": "unsupported viewer message"})


async def websocket_handler(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=15, autoping=True, max_msg_size=2 * 1024 * 1024)
    await ws.prepare(request)
    room: RoomState | None = None
    role: str | None = None
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=15)
        if first.type != WSMsgType.TEXT:
            await ws.close(code=4001, message=b"authentication required")
            return ws
        try:
            auth = json.loads(first.data)
        except json.JSONDecodeError:
            await ws.close(code=4002, message=b"invalid authentication")
            return ws
        candidate_room = safe_room(auth.get("room"))
        candidate_role = auth.get("role")
        token = auth.get("token")
        expected = TRACKER_TOKEN if candidate_role == "tracker" else VIEWER_TOKEN
        if (
            auth.get("type") != "auth" or candidate_room is None or candidate_role not in {"tracker", "viewer"}
            or not isinstance(token, str) or not hmac.compare_digest(token, expected)
        ):
            await ws.close(code=4003, message=b"authentication failed")
            return ws

        room = get_room(candidate_room)
        role = candidate_role
        sockets = room.trackers if role == "tracker" else room.viewers
        sockets.add(ws)
        await send_json(ws, {
            "type": "auth_ok", "role": role, "room": room.name, "session_id": room.current.id,
            "heartbeat_seconds": HEARTBEAT_SECONDS, "server_time_ms": now_ms(),
        })
        await send_json(ws, room_state_payload(room))
        if role == "tracker":
            await broadcast(room.viewers, {"type": "tracker_status", "online": True, "server_time_ms": now_ms()})

        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_json(ws, {"type": "error", "message": "invalid JSON"})
                    continue
                if data.get("type") == "heartbeat":
                    await send_json(ws, {"type": "heartbeat_ack", "client_time_ms": data.get("client_time_ms"), "server_time_ms": now_ms()})
                elif role == "tracker":
                    await handle_tracker_message(ws, room, data)
                else:
                    await handle_viewer_message(ws, room, data)
            elif message.type in {WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED}:
                break
    except asyncio.TimeoutError:
        await ws.close(code=4001, message=b"authentication timeout")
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
    response.headers["Permissions-Policy"] = (
        "geolocation=(self), microphone=(self), accelerometer=(self), gyroscope=(self), screen-wake-lock=(self)"
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://unpkg.com; "
        "img-src 'self' data: https://api.maptiler.com; "
        "connect-src 'self' ws: wss: https://api.maptiler.com https://unpkg.com; "
        "font-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    if request.path.endswith((".html", ".js", ".css", ".svg")) or request.path == "/":
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


async def health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True, "rooms": len(ROOMS), "time_ms": now_ms()})


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(PUBLIC_DIR / "index.html")


def create_app() -> web.Application:
    app = web.Application(middlewares=[security_headers])
    app.router.add_get("/healthz", health)
    app.router.add_get("/ws", websocket_handler)
    app.router.add_get("/", index)
    app.router.add_static("/", PUBLIC_DIR, show_index=False)
    return app


if __name__ == "__main__":
    if TRACKER_TOKEN.startswith("change-me") or VIEWER_TOKEN.startswith("change-me"):
        print("WARNING: set TRACKER_TOKEN and VIEWER_TOKEN before public deployment")
    web.run_app(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "3000")))
