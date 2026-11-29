"""TGR-WRT Vehicle Status V3.1 server.

Run locally or on Render with: python server.py
The process serves the single-page UI, a health endpoint, public config and the
tracker/viewer WebSocket relay. Runtime state is intentionally in memory, as in
V3; an application restart starts a fresh monitoring session but keeps browser
settings stored in localStorage.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

APP_VERSION = "3.1.1"
ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MAX_ROUTE_POINTS = 5000
MAX_EVENTS = 500


def now_ms() -> int:
    return int(time.time() * 1000)


def env_token(name: str, development_default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or development_default


TRACKER_TOKEN = env_token("TRACKER_TOKEN", "tracker")
VIEWER_TOKEN = env_token("VIEWER_TOKEN", "viewer")
MAPTILER_KEY = os.getenv("MAPTILER_KEY", "").strip()

DEFAULT_SETTINGS: dict[str, Any] = {
    "staleSeconds": 15,
    "offlineSeconds": 45,
    "serviceDiameter": 20,
    "serviceConfirmSeconds": 5,
    "serviceHysteresis": 5,
    "noiseThreshold": 70,
    "noiseSeconds": 20,
    "impactThreshold": 3.2,
    "impactFilterMs": 1200,
    "notificationSound": "double",
    "alarmSound": "urgent",
    "soundEnabled": True,
    "microphoneEnabled": False,
    "motionEnabled": False,
}


def initial_state() -> dict[str, Any]:
    return {
        "version": APP_VERSION,
        "startedAt": now_ms(),
        "telemetry": None,
        "route": [],
        "settings": deepcopy(DEFAULT_SETTINGS),
        "service": None,
        "vehicle": {"preset": "EE", "initials": "EE", "color": "#ef1b24"},
        "events": [],
        "pendingMessages": {},
        "incidents": {},
        "statusRequest": None,
        "connections": {"tracker": 0, "viewer": 0},
    }


state = initial_state()
state_lock = asyncio.Lock()
clients: dict[str, set[WebSocket]] = {"tracker": set(), "viewer": set()}

app = FastAPI(title="TGR-WRT Vehicle Status", version=APP_VERSION)


def public_snapshot() -> dict[str, Any]:
    snap = deepcopy(state)
    snap["pendingMessages"] = list(snap["pendingMessages"].values())
    snap["incidents"] = list(snap["incidents"].values())
    return snap


async def safe_send(ws: WebSocket, payload: dict[str, Any]) -> bool:
    try:
        await ws.send_json(payload)
        return True
    except Exception:
        return False


async def broadcast(payload: dict[str, Any], roles: tuple[str, ...] = ("tracker", "viewer")) -> None:
    dead: list[tuple[str, WebSocket]] = []
    for role in roles:
        for ws in tuple(clients[role]):
            if not await safe_send(ws, payload):
                dead.append((role, ws))
    for role, ws in dead:
        clients[role].discard(ws)
    if dead:
        state["connections"] = {key: len(value) for key, value in clients.items()}


async def broadcast_snapshot() -> None:
    await broadcast({"type": "snapshot", "state": public_snapshot()})


def clean_float(value: Any, low: float, high: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and low <= number <= high else None


def add_event(kind: str, label: str, level: str = "info", **extra: Any) -> dict[str, Any]:
    event = {
        "id": extra.pop("id", uuid.uuid4().hex),
        "kind": kind,
        "label": label,
        "level": level,
        "timestamp": extra.pop("timestamp", now_ms()),
        **extra,
    }
    state["events"].append(event)
    state["events"] = state["events"][-MAX_EVENTS:]
    return event


def incident_from_message(message: dict[str, Any]) -> dict[str, Any] | None:
    telemetry = state.get("telemetry") or {}
    lat = clean_float(message.get("lat", telemetry.get("lat")), -90, 90)
    lon = clean_float(message.get("lon", telemetry.get("lon")), -180, 180)
    if lat is None or lon is None:
        return None
    incident = {
        "id": message["id"],
        "messageId": message["id"],
        "kind": message["kind"],
        "label": message["label"],
        "timestamp": message["timestamp"],
        "lat": lat,
        "lon": lon,
    }
    state["incidents"][incident["id"]] = incident
    return incident


async def process_message(role: str, ws: WebSocket, data: dict[str, Any]) -> None:
    msg_type = str(data.get("type", ""))
    async with state_lock:
        if role == "tracker" and msg_type == "telemetry":
            lat = clean_float(data.get("lat"), -90, 90)
            lon = clean_float(data.get("lon"), -180, 180)
            if lat is None or lon is None:
                await safe_send(ws, {"type": "error", "message": "Invalid coordinates"})
                return
            telemetry = {
                "lat": lat,
                "lon": lon,
                "accuracy": clean_float(data.get("accuracy"), 0, 100000),
                "speed": clean_float(data.get("speed"), 0, 200),
                "heading": clean_float(data.get("heading"), 0, 360),
                "battery": clean_float(data.get("battery"), 0, 100),
                "noise": clean_float(data.get("noise"), 0, 100),
                "engineActive": bool(data.get("engineActive", False)),
                "motion": str(data.get("motion", "monitoring"))[:40],
                "timestamp": now_ms(),
            }
            state["telemetry"] = telemetry
            point = {k: telemetry[k] for k in ("lat", "lon", "speed", "heading", "timestamp")}
            route = state["route"]
            if not route or telemetry["timestamp"] - route[-1]["timestamp"] >= 900:
                route.append(point)
                del route[:-MAX_ROUTE_POINTS]
            await broadcast({"type": "telemetry", "telemetry": telemetry}, ("viewer", "tracker"))
            return

        if role == "tracker" and msg_type in {"crew_message", "incident"}:
            requested_kind = str(data.get("kind", "SOS" if msg_type == "crew_message" else "INCIDENT")).upper()
            kind = requested_kind if requested_kind in {"SOS", "OK", "INCIDENT"} else "INCIDENT"
            message_id = str(data.get("id") or uuid.uuid4().hex)[:80]
            if message_id in state["pendingMessages"]:
                await safe_send(ws, {"type": "server_receipt", "id": message_id, "duplicate": True})
                return
            labels = {"SOS": "CREW SOS", "OK": "CREW OK", "INCIDENT": "POSSIBLE INCIDENT"}
            message = {
                "id": message_id,
                "kind": kind,
                "label": labels[kind],
                "timestamp": now_ms(),
                "acknowledged": False,
                "acknowledgedAt": None,
                "resolved": False,
            }
            state["pendingMessages"][message_id] = message
            add_event("crew_message" if kind in {"SOS", "OK"} else "incident", labels[kind],
                      "alarm" if kind in {"SOS", "INCIDENT"} else "notice", id=message_id,
                      timestamp=message["timestamp"])
            incident = incident_from_message(message) if kind in {"SOS", "INCIDENT"} else None
            await safe_send(ws, {"type": "server_receipt", "id": message_id, "kind": kind})
            await broadcast({"type": "crew_message", "message": message, "incident": incident})
            if state.get("statusRequest") and state["statusRequest"].get("active"):
                state["statusRequest"]["active"] = False
                state["statusRequest"]["answeredAt"] = now_ms()
                await broadcast({"type": "status_answered", "kind": kind, "hideAfterMs": 2000})
            return

        if role == "viewer" and msg_type == "acknowledge":
            message_id = str(data.get("id", ""))
            message = state["pendingMessages"].get(message_id)
            if message:
                message["acknowledged"] = True
                message["acknowledgedAt"] = now_ms()
                add_event("acknowledgement", f"TEAM ACKNOWLEDGED {message['kind']}", "notice",
                          messageId=message_id)
                await broadcast({"type": "team_ack", "message": deepcopy(message)})
            return

        if role == "viewer" and msg_type == "resolve":
            message = state["pendingMessages"].get(str(data.get("id", "")))
            if message:
                message["resolved"] = True
                message["resolvedAt"] = now_ms()
                await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "delete_incident":
            incident_id = str(data.get("id", ""))
            removed = state["incidents"].pop(incident_id, None)
            if removed:
                add_event("incident_marker_deleted", "Incident location marker deleted", "info",
                          incidentId=incident_id)
                await broadcast({"type": "incident_deleted", "id": incident_id})
            return

        if role == "tracker" and msg_type == "service_event":
            inside = bool(data.get("inside"))
            label = "ARRIVED AT SERVICE" if inside else "LEFT SERVICE"
            event = add_event("service_arrival" if inside else "service_departure", label, "notice")
            await broadcast({"type": "service_event", "event": event}, ("viewer", "tracker"))
            await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "request_status":
            request_id = uuid.uuid4().hex
            state["statusRequest"] = {"id": request_id, "active": True, "timestamp": now_ms()}
            add_event("status_request", "TEAM REQUESTED CREW STATUS", "warning", id=request_id)
            await broadcast({"type": "status_request", "request": state["statusRequest"]})
            return

        if role == "viewer" and msg_type == "set_service":
            lat = clean_float(data.get("lat"), -90, 90)
            lon = clean_float(data.get("lon"), -180, 180)
            diameter = clean_float(data.get("diameter", state["settings"]["serviceDiameter"]), 2, 5000)
            if lat is not None and lon is not None and diameter is not None:
                state["service"] = {"lat": lat, "lon": lon, "diameter": diameter, "setAt": now_ms()}
                add_event("service_set", "SERVICE AREA DEFINED", "info")
                await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "clear_service":
            state["service"] = None
            add_event("service_cleared", "SERVICE AREA REMOVED", "info")
            await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "settings":
            incoming = data.get("settings") if isinstance(data.get("settings"), dict) else {}
            allowed = DEFAULT_SETTINGS.keys()
            for key in allowed:
                if key in incoming:
                    state["settings"][key] = incoming[key]
            await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "vehicle":
            vehicle = data.get("vehicle") if isinstance(data.get("vehicle"), dict) else {}
            initials = "".join(ch for ch in str(vehicle.get("initials", "")) if ch.isalnum())[:3].upper()
            color = str(vehicle.get("color", "#777777"))[:20]
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                color = "#777777"
            preset = str(vehicle.get("preset", "CUSTOM"))[:20]
            if initials:
                state["vehicle"] = {"preset": preset, "initials": initials, "color": color}
                await broadcast_snapshot()
            return

        if role == "viewer" and msg_type == "new_session":
            settings = deepcopy(state["settings"])
            service = deepcopy(state["service"])
            vehicle = deepcopy(state["vehicle"])
            state.clear()
            state.update(initial_state())
            state["settings"], state["service"], state["vehicle"] = settings, service, vehicle
            state["connections"] = {key: len(value) for key, value in clients.items()}
            add_event("new_session", "NEW SESSION STARTED", "info")
            await broadcast_snapshot()
            return

    await safe_send(ws, {"type": "error", "message": f"Unsupported message type: {msg_type}"})


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"ok": True, "version": APP_VERSION, "connections": state["connections"]})


@app.get("/config")
async def config() -> JSONResponse:
    return JSONResponse({"version": APP_VERSION, "maptilerKey": MAPTILER_KEY, "mapProvider": "maptiler" if MAPTILER_KEY else "osm"})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    role = websocket.query_params.get("role", "")
    token = websocket.query_params.get("token", "")
    expected = TRACKER_TOKEN if role == "tracker" else VIEWER_TOKEN if role == "viewer" else None
    if expected is None or token != expected:
        await websocket.close(code=4401, reason="Invalid role or token")
        return
    await websocket.accept()
    clients[role].add(websocket)
    state["connections"] = {key: len(value) for key, value in clients.items()}
    await safe_send(websocket, {"type": "hello", "role": role, "version": APP_VERSION})
    await safe_send(websocket, {"type": "snapshot", "state": public_snapshot()})
    await broadcast({"type": "connections", "connections": state["connections"]})
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await safe_send(websocket, {"type": "error", "message": "Invalid JSON"})
                continue
            if not isinstance(data, dict):
                await safe_send(websocket, {"type": "error", "message": "Message must be an object"})
                continue
            await process_message(role, websocket, data)
    except WebSocketDisconnect:
        pass
    finally:
        clients[role].discard(websocket)
        state["connections"] = {key: len(value) for key, value in clients.items()}
        await broadcast({"type": "connections", "connections": state["connections"]})


app.mount("/", StaticFiles(directory=PUBLIC, html=True), name="public")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host="0.0.0.0", port=int(os.getenv("PORT", "10000")), log_level="info")
