"""TGR-WRT Vehicle Status V3.1 server.

Memory-only FastAPI/WebSocket service for one vehicle tracker and any number of
team viewers.  Existing Render deployments can keep their TRACKER_TOKEN,
VIEWER_TOKEN and MAPTILER_KEY environment variables.
"""
from __future__ import annotations

import asyncio
import math
import os
import secrets
import time
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def haversine_m(a: dict[str, Any], b: dict[str, Any]) -> float:
    radius = 6_371_000.0
    lat1, lat2 = math.radians(float(a["lat"])), math.radians(float(b["lat"]))
    dlat = lat2 - lat1
    dlon = math.radians(float(b["lng"]) - float(a["lng"]))
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return radius * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h))


IDENTITIES = {
    "EE": {"label": "EE", "color": "#e30613", "textColor": "#ffffff"},
    "OS": {"label": "OS", "color": "#00a9df", "textColor": "#ffffff"},
    "SP": {"label": "SP", "color": "#7337a6", "textColor": "#ffffff"},
    "TK": {"label": "TK", "color": "#00a94f", "textColor": "#ffffff"},
    "OI": {"label": "OI", "color": "#f5bd00", "textColor": "#111111"},
    "KR": {"label": "KR", "color": "#111111", "textColor": "#ffffff"},
    "CUSTOM": {"label": "CAR", "color": "#70757d", "textColor": "#ffffff"},
}

DEFAULT_SETTINGS: dict[str, Any] = {
    "vehicle": {"preset": "EE", "customInitials": "CAR"},
    "service": {"enabled": True, "radiusM": 10, "confirmSeconds": 10, "hysteresisM": 5},
    "microphone": {"enabled": False, "thresholdDbfs": -28, "durationSeconds": 20},
    "motion": {"enabled": False, "impactThresholdG": 4.5, "cooldownSeconds": 20},
    "sounds": {
        "enabled": True,
        "notificationEnabled": True,
        "alarmEnabled": True,
        "notificationStyle": "chime",
        "alarmStyle": "siren",
        "notificationVolume": 0.55,
        "alarmVolume": 0.8,
    },
}

ALLOWED_SOUND_STYLES = {
    "notificationStyle": {"chime", "ping", "soft"},
    "alarmStyle": {"siren", "pulse", "bell"},
}


def clean_initials(value: Any) -> str:
    text = "".join(ch for ch in str(value or "").upper() if ch.isalnum())
    return (text[:3] or "CAR")


def merge_settings(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Merge and validate the settings accepted from a viewer."""
    result = deepcopy(current)
    if not isinstance(patch, dict):
        return result

    vehicle = patch.get("vehicle")
    if isinstance(vehicle, dict):
        preset = str(vehicle.get("preset", result["vehicle"]["preset"])).upper()
        if preset in IDENTITIES:
            result["vehicle"]["preset"] = preset
        result["vehicle"]["customInitials"] = clean_initials(
            vehicle.get("customInitials", result["vehicle"]["customInitials"])
        )

    service = patch.get("service")
    if isinstance(service, dict):
        result["service"]["enabled"] = bool(service.get("enabled", result["service"]["enabled"]))
        result["service"]["radiusM"] = max(5.0, min(500.0, float(service.get("radiusM", result["service"]["radiusM"]))))
        result["service"]["confirmSeconds"] = max(0.0, min(60.0, float(service.get("confirmSeconds", result["service"]["confirmSeconds"]))))
        result["service"]["hysteresisM"] = max(0.0, min(50.0, float(service.get("hysteresisM", result["service"]["hysteresisM"]))))

    microphone = patch.get("microphone")
    if isinstance(microphone, dict):
        result["microphone"]["enabled"] = bool(microphone.get("enabled", result["microphone"]["enabled"]))
        result["microphone"]["thresholdDbfs"] = max(-90.0, min(-1.0, float(microphone.get("thresholdDbfs", result["microphone"]["thresholdDbfs"]))))
        result["microphone"]["durationSeconds"] = max(1.0, min(120.0, float(microphone.get("durationSeconds", result["microphone"]["durationSeconds"]))))

    motion = patch.get("motion")
    if isinstance(motion, dict):
        result["motion"]["enabled"] = bool(motion.get("enabled", result["motion"]["enabled"]))
        result["motion"]["impactThresholdG"] = max(1.5, min(16.0, float(motion.get("impactThresholdG", result["motion"]["impactThresholdG"]))))
        result["motion"]["cooldownSeconds"] = max(5.0, min(300.0, float(motion.get("cooldownSeconds", result["motion"]["cooldownSeconds"]))))

    sounds = patch.get("sounds")
    if isinstance(sounds, dict):
        for key in ("enabled", "notificationEnabled", "alarmEnabled"):
            result["sounds"][key] = bool(sounds.get(key, result["sounds"][key]))
        for key, allowed in ALLOWED_SOUND_STYLES.items():
            candidate = str(sounds.get(key, result["sounds"][key]))
            if candidate in allowed:
                result["sounds"][key] = candidate
        for key in ("notificationVolume", "alarmVolume"):
            result["sounds"][key] = max(0.0, min(1.0, float(sounds.get(key, result["sounds"][key]))))
    return result


def identity_view(settings: dict[str, Any]) -> dict[str, str]:
    preset = settings["vehicle"]["preset"]
    identity = deepcopy(IDENTITIES[preset])
    if preset == "CUSTOM":
        identity["label"] = clean_initials(settings["vehicle"]["customInitials"])
    identity["preset"] = preset
    return identity


class VehicleState:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.clients: dict[WebSocket, str] = {}
        self.latest: dict[str, Any] | None = None
        self.route: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        self.settings = deepcopy(DEFAULT_SETTINGS)
        self.service_center: dict[str, float] | None = None
        self.service_state: str = "unknown"
        self.service_pending: tuple[str, float] | None = None
        self.messages: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.incidents: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.requests: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.events: list[dict[str, Any]] = []
        self.sensor: dict[str, Any] = {"microphone": {"state": "off"}, "motion": {"state": "off"}}
        self.session_started = iso_now()

    def log_event(self, event_type: str, label: str, **extra: Any) -> dict[str, Any]:
        event = {"id": secrets.token_urlsafe(8), "type": event_type, "label": label, "createdAt": iso_now(), **extra}
        self.events.append(event)
        self.events = self.events[-500:]
        return event

    def outstanding(self) -> int:
        return sum(1 for item in self.messages.values() if item.get("requiresAcknowledgement") and not item.get("acknowledgedAt"))

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "snapshot",
            "serverTime": iso_now(),
            "latest": self.latest,
            "route": self.route[-10_000:],
            "history": self.history[-10:],
            "settings": self.settings,
            "identity": identity_view(self.settings),
            "serviceCenter": self.service_center,
            "serviceState": self.service_state,
            "messages": list(self.messages.values())[-200:],
            "incidents": list(self.incidents.values())[-200:],
            "requests": list(self.requests.values())[-20:],
            "events": self.events[-200:],
            "sensor": self.sensor,
            "outstanding": self.outstanding(),
            "sessionStarted": self.session_started,
        }

    async def send(self, ws: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await ws.send_json(payload)
        except Exception:
            self.clients.pop(ws, None)

    async def broadcast(self, payload: dict[str, Any], roles: set[str] | None = None) -> None:
        targets = [(ws, role) for ws, role in list(self.clients.items()) if roles is None or role in roles]
        if not targets:
            return
        await asyncio.gather(*(self.send(ws, payload) for ws, _ in targets), return_exceptions=True)

    async def broadcast_snapshot(self) -> None:
        await self.broadcast(self.snapshot())

    async def clear_answered_request(self, request_id: str) -> None:
        await asyncio.sleep(2)
        async with self.lock:
            request = self.requests.get(request_id)
            if not request or not request.get("answeredAt"):
                return
            self.requests.pop(request_id, None)
        await self.broadcast({"type": "status_request_cleared", "requestId": request_id})

    async def handle_gps(self, data: dict[str, Any]) -> None:
        try:
            point = {
                "lat": float(data["lat"]),
                "lng": float(data["lng"]),
                "accuracy": max(0.0, float(data.get("accuracy") or 0)),
                "speedKph": max(0.0, float(data.get("speedKph") or 0)),
                "heading": None if data.get("heading") is None else float(data["heading"]) % 360,
                "timestamp": str(data.get("timestamp") or iso_now()),
                "receivedAt": iso_now(),
            }
        except (KeyError, TypeError, ValueError):
            return
        async with self.lock:
            self.latest = point
            if not self.route or haversine_m(self.route[-1], point) >= 1.0 or point["speedKph"] > 2:
                self.route.append(point)
                self.route = self.route[-10_000:]
            service_event = self._evaluate_service(point)
        await self.broadcast({"type": "gps", "point": point})
        if service_event:
            await self.broadcast(service_event)

    def _evaluate_service(self, point: dict[str, Any]) -> dict[str, Any] | None:
        cfg = self.settings["service"]
        if not cfg["enabled"] or not self.service_center:
            self.service_pending = None
            return None
        distance = haversine_m(point, self.service_center)
        allowance = min(point.get("accuracy") or 0, cfg["radiusM"])
        enter_limit = cfg["radiusM"] + allowance
        exit_limit = cfg["radiusM"] + cfg["hysteresisM"] + allowance
        candidate = "inside" if distance <= enter_limit else "outside" if distance >= exit_limit else self.service_state
        if self.service_state == "unknown":
            self.service_state = candidate
            return None
        if candidate == self.service_state:
            self.service_pending = None
            return None
        now = time.monotonic()
        if not self.service_pending or self.service_pending[0] != candidate:
            self.service_pending = (candidate, now)
            return None
        if now - self.service_pending[1] < cfg["confirmSeconds"]:
            return None
        self.service_state = candidate
        self.service_pending = None
        label = "Arrived at service" if candidate == "inside" else "Left service"
        event = self.log_event("service", label, distanceM=round(distance, 1))
        return {"type": "service_event", "state": candidate, "event": event}

    async def crew_message(self, ws: WebSocket, data: dict[str, Any]) -> None:
        message_id = clean_message_id(data.get("id"))
        kind = str(data.get("messageType", "")).lower()
        if kind not in {"crew_ok", "sos"} or not message_id:
            return
        incident = None
        async with self.lock:
            existing = self.messages.get(message_id)
            if existing:
                message = existing
            else:
                request_id = str(data.get("requestId") or "") or None
                message = {
                    "id": message_id,
                    "messageType": kind,
                    "label": "CREW OK" if kind == "crew_ok" else "CREW SOS",
                    "createdAt": str(data.get("createdAt") or iso_now()),
                    "receivedAt": iso_now(),
                    "position": data.get("position") or self.latest,
                    "speedKph": (data.get("position") or self.latest or {}).get("speedKph"),
                    "requestId": request_id,
                    "requiresAcknowledgement": True,
                    "acknowledgedAt": None,
                    "resolvedAt": None,
                    "vehicle": identity_view(self.settings),
                }
                self.messages[message_id] = message
                self.messages = OrderedDict(list(self.messages.items())[-500:])
                self.log_event(kind, message["label"], messageId=message_id)
                if kind == "sos":
                    incident = self._create_incident(message_id, "sos", "CREW SOS", message.get("position"))
                if request_id and request_id in self.requests:
                    self.requests[request_id]["answeredAt"] = iso_now()
                    self.requests[request_id]["answerMessageId"] = message_id
                    asyncio.create_task(self.clear_answered_request(request_id))
        await self.send(ws, {"type": "message_receipt", "messageId": message_id, "receivedAt": message["receivedAt"]})
        await self.broadcast({"type": "crew_message", "message": message, "outstanding": self.outstanding()})
        if incident:
            await self.broadcast({"type": "incident_marker", "incident": incident})
        if message.get("requestId"):
            await self.broadcast({"type": "status_request_answered", "requestId": message["requestId"], "messageId": message_id})
        if message.get("acknowledgedAt"):
            await self.send(ws, {"type": "message_acknowledged", "message": message, "outstanding": self.outstanding()})

    def _create_incident(self, source_id: str, incident_type: str, label: str, position: Any) -> dict[str, Any]:
        incident_id = f"incident-{source_id}"
        if incident_id in self.incidents:
            return self.incidents[incident_id]
        incident = {
            "id": incident_id,
            "sourceMessageId": source_id,
            "incidentType": incident_type,
            "label": label,
            "createdAt": iso_now(),
            "position": position or self.latest,
        }
        self.incidents[incident_id] = incident
        self.incidents = OrderedDict(list(self.incidents.items())[-500:])
        return incident

    async def incident_event(self, data: dict[str, Any]) -> None:
        source_id = clean_message_id(data.get("id")) or secrets.token_urlsafe(10)
        async with self.lock:
            if source_id in self.messages:
                message = self.messages[source_id]
                incident = self.incidents.get(f"incident-{source_id}") or self._create_incident(
                    source_id, "incident", "POSSIBLE INCIDENT", message.get("position")
                )
            else:
                message = {
                    "id": source_id,
                    "messageType": "incident",
                    "label": "POSSIBLE INCIDENT",
                    "createdAt": str(data.get("createdAt") or iso_now()),
                    "receivedAt": iso_now(),
                    "position": data.get("position") or self.latest,
                    "speedKph": (data.get("position") or self.latest or {}).get("speedKph"),
                    "requiresAcknowledgement": True,
                    "acknowledgedAt": None,
                    "resolvedAt": None,
                    "vehicle": identity_view(self.settings),
                    "details": data.get("details") or {},
                }
                self.messages[source_id] = message
                self.log_event("incident", message["label"], messageId=source_id)
                incident = self._create_incident(source_id, "incident", "POSSIBLE INCIDENT", message.get("position"))
        await self.broadcast({"type": "crew_message", "message": message, "outstanding": self.outstanding()})
        await self.broadcast({"type": "incident_marker", "incident": incident})


STATE = VehicleState()


def clean_message_id(value: Any) -> str:
    value = str(value or "")
    return value[:96] if value and all(ch.isalnum() or ch in "-_.:" for ch in value) else ""


def token_for(role: str) -> str:
    env_name = "TRACKER_TOKEN" if role == "tracker" else "VIEWER_TOKEN"
    return os.getenv(env_name, "tracker" if role == "tracker" else "viewer")


def authorized(role: str, token: str) -> bool:
    return role in {"tracker", "viewer"} and secrets.compare_digest(token, token_for(role))


app = FastAPI(title="TGR-WRT Vehicle Status", version="3.1.0")
app.mount("/static", StaticFiles(directory=PUBLIC), name="static")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(self), microphone=(self), accelerometer=(self), gyroscope=(self)"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://unpkg.com; "
        "img-src 'self' data: blob: https://*.tile.openstreetmap.org https://api.maptiler.com; "
        "connect-src 'self' ws: wss: https://api.maptiler.com; font-src 'self' data:; media-src 'self' blob:"
    )
    return response


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "version": "3.1.0", "clients": len(STATE.clients), "serverTime": iso_now()}


@app.get("/config")
async def config() -> dict[str, Any]:
    return {"maptilerKey": os.getenv("MAPTILER_KEY", ""), "version": "3.1.0"}


@app.get("/")
@app.get("/viewer")
@app.get("/phone")
@app.get("/tracker")
async def index() -> FileResponse:
    return FileResponse(PUBLIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/state")
async def state(token: str, role: str = "viewer") -> JSONResponse:
    if not authorized(role, token):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return JSONResponse(STATE.snapshot(), headers={"Cache-Control": "no-store"})


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    role = ws.query_params.get("role", "")
    token = ws.query_params.get("token", "")
    if not authorized(role, token):
        await ws.close(code=4401, reason="Unauthorized")
        return
    await ws.accept()
    STATE.clients[ws] = role
    await STATE.send(ws, STATE.snapshot())
    await STATE.broadcast({"type": "presence", "trackerOnline": any(r == "tracker" for r in STATE.clients.values())})
    try:
        while True:
            data = await ws.receive_json()
            if not isinstance(data, dict):
                continue
            message_type = data.get("type")
            if role == "tracker":
                if message_type == "gps":
                    await STATE.handle_gps(data)
                elif message_type == "crew_message":
                    await STATE.crew_message(ws, data)
                elif message_type == "incident_event":
                    await STATE.incident_event(data)
                elif message_type == "sensor_status":
                    async with STATE.lock:
                        sensor_name = str(data.get("sensor", ""))
                        if sensor_name in {"microphone", "motion", "battery"}:
                            STATE.sensor[sensor_name] = {k: v for k, v in data.items() if k != "type"}
                    await STATE.broadcast({"type": "sensor_status", "sensor": sensor_name, "value": STATE.sensor.get(sensor_name)}, {"viewer"})
            elif role == "viewer":
                if message_type == "acknowledge_message":
                    message_id = clean_message_id(data.get("messageId"))
                    async with STATE.lock:
                        message = STATE.messages.get(message_id)
                        if message and not message.get("acknowledgedAt"):
                            message["acknowledgedAt"] = iso_now()
                            STATE.log_event("acknowledgement", f"Team acknowledged {message['label']}", messageId=message_id)
                    if message:
                        await STATE.broadcast({"type": "message_acknowledged", "message": message, "outstanding": STATE.outstanding()})
                elif message_type == "resolve_message":
                    message_id = clean_message_id(data.get("messageId"))
                    async with STATE.lock:
                        message = STATE.messages.get(message_id)
                        if message and message.get("messageType") in {"sos", "incident"}:
                            message["resolvedAt"] = iso_now()
                            STATE.log_event("resolved", f"Resolved {message['label']}", messageId=message_id)
                    if message:
                        await STATE.broadcast({"type": "message_resolved", "message": message, "outstanding": STATE.outstanding()})
                elif message_type == "request_status":
                    request_id = clean_message_id(data.get("id")) or secrets.token_urlsafe(10)
                    request = {"id": request_id, "createdAt": iso_now(), "answeredAt": None}
                    async with STATE.lock:
                        STATE.requests[request_id] = request
                        STATE.requests = OrderedDict(list(STATE.requests.items())[-20:])
                    await STATE.broadcast({"type": "status_request", "request": request})
                elif message_type == "delete_incident_marker":
                    incident_id = clean_message_id(data.get("incidentId"))
                    async with STATE.lock:
                        removed = STATE.incidents.pop(incident_id, None)
                    if removed:
                        await STATE.broadcast({"type": "incident_marker_deleted", "incidentId": incident_id})
                elif message_type == "update_settings":
                    async with STATE.lock:
                        STATE.settings = merge_settings(STATE.settings, data.get("settings") or {})
                        settings = STATE.settings
                    await STATE.broadcast({"type": "settings_updated", "settings": settings, "identity": identity_view(settings)})
                elif message_type == "set_service":
                    try:
                        center = {"lat": float(data["lat"]), "lng": float(data["lng"])}
                    except (KeyError, TypeError, ValueError):
                        continue
                    async with STATE.lock:
                        STATE.service_center = center
                        STATE.service_state = "unknown"
                        STATE.service_pending = None
                    await STATE.broadcast({"type": "service_updated", "center": center})
                elif message_type == "clear_service":
                    async with STATE.lock:
                        STATE.service_center = None
                        STATE.service_state = "unknown"
                        STATE.service_pending = None
                    await STATE.broadcast({"type": "service_updated", "center": None})
                elif message_type == "new_session":
                    async with STATE.lock:
                        if STATE.route:
                            STATE.history.append({"startedAt": STATE.session_started, "endedAt": iso_now(), "route": STATE.route})
                            STATE.history = STATE.history[-10:]
                        STATE.route = []
                        STATE.session_started = iso_now()
                        STATE.log_event("session", "New tracking session")
                    await STATE.broadcast_snapshot()
    except WebSocketDisconnect:
        pass
    finally:
        STATE.clients.pop(ws, None)
        await STATE.broadcast({"type": "presence", "trackerOnline": any(r == "tracker" for r in STATE.clients.values())})
