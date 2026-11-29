from __future__ import annotations

import asyncio
import hashlib
import hmac
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

PUBLIC_DIR = Path(__file__).parent / "public"
ROOM_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
TRACKER_TOKEN_KEY = web.AppKey("tracker_token", str)
VIEWER_TOKEN_KEY = web.AppKey("viewer_token", str)
HISTORY_LIMIT_KEY = web.AppKey("history_limit", int)
ROOMS_KEY = web.AppKey("rooms", dict)
STATE_KEY = web.AppKey("state", dict)

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(self), screen-wake-lock=(self)",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' https://unpkg.com; "
        "style-src 'self' https://unpkg.com; "
       "img-src 'self' data: https://*.tile.openstreetmap.org https://api.maptiler.com; "
        "connect-src 'self' ws: wss:; font-src 'self'; object-src 'none'; "
        "base-uri 'self'; frame-ancestors 'none'"
    ),
}


def now_ms() -> int:
    return int(time.time() * 1000)


def token_matches(actual: Any, expected: str) -> bool:
    return isinstance(actual, str) and hmac.compare_digest(actual, expected)


def finite_number(value: Any, minimum: float, maximum: float, nullable: bool = False) -> float | None:
    if nullable and value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    result = float(value)
    if not math.isfinite(result) or result < minimum or result > maximum:
        raise ValueError("number outside allowed range")
    return result


def sanitize_point(raw: Any, sequence: int) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        return {
            "lat": finite_number(raw.get("lat"), -90, 90),
            "lon": finite_number(raw.get("lon"), -180, 180),
            "accuracy": finite_number(raw.get("accuracy"), 0, 10000),
            "speed": finite_number(raw.get("speed"), 0, 150, nullable=True),
            "heading": finite_number(raw.get("heading"), 0, 360, nullable=True),
            "gpsTimestamp": finite_number(raw.get("gpsTimestamp"), 0, now_ms() + 60_000),
            "serverReceivedAt": now_ms(),
            "seq": sequence,
        }
    except ValueError:
        return None


@web.middleware
async def security_headers(request: web.Request, handler):
    response = await handler(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value
    if request.path.endswith(".html") or request.path == "/":
        response.headers["Cache-Control"] = "no-store"
    return response


def get_room(app: web.Application, name: str) -> dict[str, Any]:
    rooms = app[ROOMS_KEY]
    if name not in rooms:
        rooms[name] = {"history": [], "viewers": set(), "tracker": None}
    return rooms[name]


async def send_json_safe(ws: web.WebSocketResponse, message: dict[str, Any]) -> None:
    if not ws.closed:
        try:
            await ws.send_json(message)
        except (ConnectionError, RuntimeError):
            pass


async def broadcast(room: dict[str, Any], message: dict[str, Any]) -> None:
    viewers = list(room["viewers"])
    if viewers:
        await asyncio.gather(*(send_json_safe(ws, message) for ws in viewers))


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(PUBLIC_DIR / "index.html")


async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "rooms": len(request.app[ROOMS_KEY])})


async def websocket_handler(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    ws = web.WebSocketResponse(max_msg_size=16 * 1024, heartbeat=30)
    await ws.prepare(request)
    role = room_name = None
    room = None

    try:
        try:
            first = await asyncio.wait_for(ws.receive(), timeout=10)
        except TimeoutError:
            await ws.close(code=4001, message=b"Authentication timeout")
            return ws

        if first.type != WSMsgType.TEXT:
            await ws.close(code=4002, message=b"Invalid authentication request")
            return ws
        try:
            auth = first.json()
        except (ValueError, TypeError):
            await ws.close(code=4002, message=b"Invalid authentication request")
            return ws

        role = auth.get("role")
        room_name = auth.get("room")
        if auth.get("type") != "auth" or role not in {"tracker", "viewer"} or not isinstance(room_name, str) or not ROOM_PATTERN.fullmatch(room_name):
            await ws.close(code=4002, message=b"Invalid authentication request")
            return ws

        expected = app[TRACKER_TOKEN_KEY] if role == "tracker" else app[VIEWER_TOKEN_KEY]
        if not token_matches(auth.get("token"), expected):
            await ws.close(code=4003, message=b"Invalid token")
            return ws

        room = get_room(app, room_name)
        if role == "tracker":
            old_tracker = room["tracker"]
            room["tracker"] = ws
            if old_tracker and old_tracker is not ws and not old_tracker.closed:
                await old_tracker.close(code=4004, message=b"Replaced by another tracker")
            await broadcast(room, {"type": "tracker-status", "online": True})
        else:
            room["viewers"].add(ws)

        await ws.send_json({
            "type": "auth-ok",
            "role": role,
            "room": room_name,
            "trackerOnline": bool(room["tracker"]),
            "history": room["history"] if role == "viewer" else None,
        })

        async for message in ws:
            if message.type != WSMsgType.TEXT:
                continue
            try:
                payload = message.json()
            except (ValueError, TypeError):
                await send_json_safe(ws, {"type": "error", "message": "Invalid JSON"})
                continue
            if role == "tracker" and payload.get("type") == "point":
                app[STATE_KEY]["sequence"] += 1
                point = sanitize_point(payload.get("point"), app[STATE_KEY]["sequence"])
                if point is None:
                    app[STATE_KEY]["sequence"] -= 1
                    await send_json_safe(ws, {"type": "error", "message": "Invalid point"})
                    continue
                room["history"].append(point)
                excess = len(room["history"]) - app[HISTORY_LIMIT_KEY]
                if excess > 0:
                    del room["history"][:excess]
                await broadcast(room, {"type": "point", "point": point})
                await send_json_safe(ws, {"type": "ack", "seq": point["seq"], "gpsTimestamp": point["gpsTimestamp"]})
    finally:
        if room is not None:
            if role == "tracker" and room["tracker"] is ws:
                room["tracker"] = None
                await broadcast(room, {"type": "tracker-status", "online": False})
            elif role == "viewer":
                room["viewers"].discard(ws)
            if room["tracker"] is None and not room["viewers"]:
                app[ROOMS_KEY].pop(room_name, None)
    return ws


def create_app(tracker_token: str | None = None, viewer_token: str | None = None, history_limit: int | None = None) -> web.Application:
    tracker_token = tracker_token or os.environ.get("TRACKER_TOKEN")
    viewer_token = viewer_token or os.environ.get("VIEWER_TOKEN")
    if not tracker_token or not viewer_token:
        raise RuntimeError("TRACKER_TOKEN and VIEWER_TOKEN environment variables are required")

    configured_limit = history_limit if history_limit is not None else int(os.environ.get("HISTORY_LIMIT", "5000"))
    app = web.Application(middlewares=[security_headers])
    app[TRACKER_TOKEN_KEY] = tracker_token
    app[VIEWER_TOKEN_KEY] = viewer_token
    app[HISTORY_LIMIT_KEY] = max(100, min(20000, configured_limit))
    app[ROOMS_KEY] = {}
    app[STATE_KEY] = {"sequence": 0}
    app.router.add_get("/", index)
    app.router.add_get("/healthz", health)
    app.router.add_get("/ws", websocket_handler)
    app.router.add_static("/", PUBLIC_DIR, show_index=False)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "3000")))
