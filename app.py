"""Rally Live Tracker V2.

A browser-only GPS relay and live viewer built on aiohttp WebSockets.
All route/session data is intentionally kept in memory and disappears when the
service restarts.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import math
import os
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
MAX_ACCURACY_M = float(os.getenv("MAX_ACCURACY_M", "75"))
STATIONARY_SPEED_MPS = float(os.getenv("STATIONARY_SPEED_MPS", "1.5"))
MAX_PLAUSIBLE_SPEED_MPS = float(os.getenv("MAX_PLAUSIBLE_SPEED_MPS", "120"))
SYNC_CHUNK_SIZE = 250
HEARTBEAT_SECONDS = 10


def now_ms() -> int:
    return int(time.time() * 1000)


def new_session_id() -> str:
    return f"session-{now_ms()}-{uuid.uuid4().hex[:6]}"


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * radius * math.atan2(math.sqrt(a), math.sqrt(1 - a))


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

    def wire(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SessionRecord:
    id: str = field(default_factory=new_session_id)
    started_ms: int = field(default_factory=now_ms)
    ended_ms: int | None = None
    points: deque[TrackPoint] = field(
        default_factory=lambda: deque(maxlen=HISTORY_LIMIT)
    )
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
class RoomState:
    name: str
    current: SessionRecord = field(default_factory=SessionRecord)
    history: deque[SessionRecord] = field(
        default_factory=lambda: deque(maxlen=SESSION_HISTORY_LIMIT)
    )
    trackers: set[web.WebSocketResponse] = field(default_factory=set)
    viewers: set[web.WebSocketResponse] = field(default_factory=set)
    last_gps_received_ms: int | None = None
    last_raw: dict[str, Any] | None = None
    recent_client_ids: dict[str, tuple[str, int, bool, str]] = field(default_factory=dict)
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
        return self.current


ROOMS: dict[str, RoomState] = {}


def get_room(name: str) -> RoomState:
    return ROOMS.setdefault(name, RoomState(name=name))


def safe_room(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    room = value.strip()
    if not room or len(room) > 64:
        return None
    if not all(ch.isalnum() or ch in "-_." for ch in room):
        return None
    return room


def finite_number(value: Any, *, optional: bool = False) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("value must be finite")
    return number


def normalize_position(payload: dict[str, Any], received_ms: int) -> dict[str, Any]:
    lat = finite_number(payload.get("lat"))
    lon = finite_number(payload.get("lon"))
    accuracy = finite_number(payload.get("accuracy"))
    speed = finite_number(payload.get("speed_mps"), optional=True)
    heading = finite_number(payload.get("heading"), optional=True)
    altitude = finite_number(payload.get("altitude"), optional=True)
    gps_time = finite_number(payload.get("gps_time_ms"), optional=True)

    assert lat is not None and lon is not None and accuracy is not None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("coordinates are out of range")
    if not 0 <= accuracy <= 10_000:
        raise ValueError("accuracy is out of range")
    if speed is not None and speed < 0:
        speed = 0.0
    if heading is not None:
        heading %= 360

    return {
        "lat": lat,
        "lon": lon,
        "accuracy": accuracy,
        "speed_mps": speed,
        "heading": heading,
        "altitude": altitude,
        "gps_time_ms": int(gps_time if gps_time is not None else received_ms),
        "received_ms": received_ms,
    }


def add_position(room: RoomState, payload: dict[str, Any]) -> tuple[bool, str, TrackPoint | None]:
    """Validate/filter a GPS update and append it when accepted.

    The room's GPS receipt timestamp is updated for every valid GPS update, even
    when the coordinate is filtered out. That lets the viewer show connection
    freshness independently from route-point growth.
    """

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
    measured_speed = point.speed_mps if point.speed_mps is not None else 0.0
    session.max_speed_mps = max(session.max_speed_mps, measured_speed)
    return True, "accepted", point


async def send_json(ws: web.WebSocketResponse, payload: dict[str, Any]) -> bool:
    if ws.closed:
        return False
    try:
        await ws.send_str(json.dumps(payload, separators=(",", ":")))
        return True
    except (ConnectionError, RuntimeError):
        return False


async def broadcast(sockets: set[web.WebSocketResponse], payload: dict[str, Any]) -> None:
    if not sockets:
        return
    targets = list(sockets)
    results = await asyncio.gather(
        *(send_json(ws, payload) for ws in targets), return_exceptions=True
    )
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
        "latest": room.current.latest.wire() if room.current.latest else None,
    }


async def send_session_points(
    ws: web.WebSocketResponse,
    session: SessionRecord,
    *,
    message_prefix: str,
    after_seq: int = 0,
) -> None:
    points = [point for point in session.points if point.seq > after_seq]
    first_available = session.points[0].seq if session.points else 1
    truncated = bool(after_seq and after_seq < first_available - 1)
    await send_json(
        ws,
        {
            "type": f"{message_prefix}_begin",
            "session": session.summary(session.ended_ms is None),
            "after_seq": after_seq,
            "truncated": truncated,
            "point_count": len(points),
        },
    )
    for index in range(0, len(points), SYNC_CHUNK_SIZE):
        await send_json(
            ws,
            {
                "type": f"{message_prefix}_points",
                "session_id": session.id,
                "points": [point.wire() for point in points[index : index + SYNC_CHUNK_SIZE]],
            },
        )
    await send_json(
        ws,
        {
            "type": f"{message_prefix}_end",
            "session": session.summary(session.ended_ms is None),
            "last_seq": session.latest.seq if session.latest else 0,
        },
    )


async def send_sync(ws: web.WebSocketResponse, room: RoomState, request: dict[str, Any]) -> None:
    requested_session = request.get("session_id")
    after_seq = request.get("after_seq", 0)
    if not isinstance(after_seq, int) or after_seq < 0:
        after_seq = 0

    if requested_session != room.current.id:
        after_seq = 0
    await send_json(ws, room_state_payload(room))
    await send_session_points(ws, room.current, message_prefix="sync", after_seq=after_seq)


async def handle_tracker_message(
    ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]
) -> None:
    if data.get("type") != "position":
        await send_json(ws, {"type": "error", "message": "unsupported tracker message"})
        return
    client_id = data.get("client_id")
    if isinstance(client_id, str) and client_id in room.recent_client_ids:
        old_session_id, old_seq, old_accepted, old_reason = room.recent_client_ids[client_id]
        await send_json(
            ws,
            {
                "type": "position_ack",
                "client_id": client_id,
                "accepted": old_accepted,
                "reason": f"duplicate_{old_reason}",
                "server_time_ms": now_ms(),
                "session_id": old_session_id,
                "seq": old_seq,
            },
        )
        return
    try:
        async with room.lock:
            accepted, reason, point = add_position(room, data)
            session_summary = room.current.summary(True)
            if isinstance(client_id, str):
                room.recent_client_ids[client_id] = (
                    room.current.id,
                    point.seq if point else 0,
                    accepted,
                    reason,
                )
                if len(room.recent_client_ids) > 10_000:
                    room.recent_client_ids.pop(next(iter(room.recent_client_ids)))
    except (ValueError, TypeError) as exc:
        await send_json(
            ws,
            {
                "type": "position_ack",
                "client_id": client_id,
                "accepted": False,
                "reason": str(exc),
            },
        )
        return

    ack = {
        "type": "position_ack",
        "client_id": data.get("client_id"),
        "accepted": accepted,
        "reason": reason,
        "server_time_ms": now_ms(),
        "session_id": room.current.id,
        "seq": point.seq if point else 0,
    }
    await send_json(ws, ack)

    if accepted and point is not None:
        await broadcast(
            room.viewers,
            {
                "type": "position",
                "session_id": room.current.id,
                "point": point.wire(),
                "session": session_summary,
                "last_gps_received_ms": room.last_gps_received_ms,
            },
        )
    else:
        await broadcast(
            room.viewers,
            {
                "type": "telemetry",
                "session_id": room.current.id,
                "accepted": False,
                "filter_reason": reason,
                "last_gps_received_ms": room.last_gps_received_ms,
                "speed_mps": room.last_raw.get("speed_mps") if room.last_raw else None,
                "accuracy": room.last_raw.get("accuracy") if room.last_raw else None,
                "gps_time_ms": room.last_raw.get("gps_time_ms") if room.last_raw else None,
                "session": session_summary,
            },
        )


async def handle_viewer_message(
    ws: web.WebSocketResponse, room: RoomState, data: dict[str, Any]
) -> None:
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
            auth.get("type") != "auth"
            or candidate_room is None
            or candidate_role not in {"tracker", "viewer"}
            or not isinstance(token, str)
            or not hmac.compare_digest(token, expected)
        ):
            await ws.close(code=4003, message=b"authentication failed")
            return ws

        room = get_room(candidate_room)
        role = candidate_role
        sockets = room.trackers if role == "tracker" else room.viewers
        sockets.add(ws)
        await send_json(
            ws,
            {
                "type": "auth_ok",
                "role": role,
                "room": room.name,
                "session_id": room.current.id,
                "heartbeat_seconds": HEARTBEAT_SECONDS,
                "server_time_ms": now_ms(),
            },
        )

        if role == "viewer":
            # The viewer supplies its last session/sequence after auth so a
            # resumed tab receives only the points it missed.
            await send_json(ws, room_state_payload(room))
        else:
            await send_json(ws, room_state_payload(room))
            await broadcast(
                room.viewers,
                {"type": "tracker_status", "online": True, "server_time_ms": now_ms()},
            )

        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    data = json.loads(message.data)
                except json.JSONDecodeError:
                    await send_json(ws, {"type": "error", "message": "invalid JSON"})
                    continue
                if data.get("type") == "heartbeat":
                    await send_json(
                        ws,
                        {
                            "type": "heartbeat_ack",
                            "client_time_ms": data.get("client_time_ms"),
                            "server_time_ms": now_ms(),
                        },
                    )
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
                await broadcast(
                    room.viewers,
                    {"type": "tracker_status", "online": False, "server_time_ms": now_ms()},
                )
    return ws


@web.middleware
async def security_headers(request: web.Request, handler: Any) -> web.StreamResponse:
    response = await handler(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), screen-wake-lock=(self)"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://unpkg.com; "
        "img-src 'self' data: https://api.maptiler.com; "
        "connect-src 'self' ws: wss: https://api.maptiler.com https://unpkg.com; "
        "font-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    if request.path.endswith((".html", ".js", ".css")) or request.path == "/":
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
