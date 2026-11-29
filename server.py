#!/usr/bin/env python3
"""TGR-WRT Vehicle Status V3.1.1 — aiohttp relay and static server."""
from __future__ import annotations

import asyncio
import json
import math
import os
import secrets
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

VERSION = "3.1.1"
ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MAX_HISTORY = int(os.getenv("MAX_HISTORY_POINTS", "10000"))

DEFAULT_SETTINGS = {
    "serviceDiameter": 20,
    "serviceConfirmSeconds": 5,
    "serviceHysteresisMeters": 5,
    "noiseThreshold": 70,
    "noiseDurationSeconds": 20,
    "impactThresholdG": 3.0,
    "impactCooldownSeconds": 20,
    "notificationSound": "chime",
    "alarmSound": "urgent",
    "soundEnabled": True,
}
DEFAULT_VEHICLE = {"preset": "EE", "initials": "EE", "color": "#e30613"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def clean_initials(value: Any) -> str:
    text = "".join(ch for ch in str(value or "").upper() if ch.isalnum())
    return (text[:3] or "CAR")


def validate_telemetry(data: dict[str, Any]) -> dict[str, Any]:
    if not finite(data.get("lat")) or not finite(data.get("lon")):
        raise ValueError("lat and lon are required numeric values")
    lat, lon = float(data["lat"]), float(data["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat or lon out of range")
    out: dict[str, Any] = {"lat": lat, "lon": lon}
    for key in ("accuracy", "speed", "heading", "battery", "noise", "acceleration"):
        if finite(data.get(key)):
            out[key] = float(data[key])
    if "battery" in out and not (0 <= out["battery"] <= 100):
        out.pop("battery")
    out["clientTimestamp"] = str(data.get("clientTimestamp") or "")[:64]
    out["timestamp"] = utc_now()
    return out


class VehicleHub:
    def __init__(self) -> None:
        self.trackers: set[web.WebSocketResponse] = set()
        self.viewers: set[web.WebSocketResponse] = set()
        self.latest: dict[str, Any] | None = None
        self.history: list[dict[str, Any]] = []
        self.service: dict[str, Any] | None = None
        self.settings = deepcopy(DEFAULT_SETTINGS)
        self.vehicle = deepcopy(DEFAULT_VEHICLE)
        self.messages: dict[str, dict[str, Any]] = {}
        self.incidents: dict[str, dict[str, Any]] = {}
        self.seen_client_messages: dict[str, str] = {}
        self.status_request: dict[str, Any] | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "type": "state",
            "version": VERSION,
            "latest": self.latest,
            "history": self.history,
            "service": self.service,
            "settings": self.settings,
            "vehicle": self.vehicle,
            "messages": list(self.messages.values()),
            "incidents": list(self.incidents.values()),
            "statusRequest": self.status_request,
            "connected": {"trackers": len(self.trackers), "viewers": len(self.viewers)},
            "serverTimestamp": utc_now(),
        }

    async def send(self, ws: web.WebSocketResponse, payload: dict[str, Any]) -> None:
        if not ws.closed:
            await ws.send_json(payload)

    async def broadcast(self, targets: set[web.WebSocketResponse], payload: dict[str, Any]) -> None:
        dead = []
        for ws in tuple(targets):
            try:
                await self.send(ws, payload)
            except (ConnectionError, RuntimeError):
                dead.append(ws)
        for ws in dead:
            targets.discard(ws)

    async def broadcast_all(self, payload: dict[str, Any]) -> None:
        await asyncio.gather(self.broadcast(self.trackers, payload), self.broadcast(self.viewers, payload))

    async def connection_status(self) -> None:
        await self.broadcast_all({
            "type": "connections",
            "trackers": len(self.trackers),
            "viewers": len(self.viewers),
            "timestamp": utc_now(),
        })

    def new_id(self, prefix: str) -> str:
        return f"{prefix}-{int(datetime.now().timestamp() * 1000)}-{secrets.token_hex(3)}"

    async def tracker_message(self, ws: web.WebSocketResponse, data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == "telemetry":
            telemetry = validate_telemetry(data)
            self.latest = telemetry
            self.history.append(telemetry)
            if len(self.history) > MAX_HISTORY:
                del self.history[:-MAX_HISTORY]
            await self.broadcast(self.viewers, {"type": "telemetry", **telemetry})
            await self.send(ws, {"type": "delivery", "kind": "telemetry", "timestamp": utc_now()})
            return

        if kind in {"crew_message", "incident"}:
            category = str(data.get("category") or ("POSSIBLE_INCIDENT" if kind == "incident" else "CREW_OK")).upper()
            if category not in {"CREW_OK", "SOS", "POSSIBLE_INCIDENT", "NOISE_WARNING"}:
                raise ValueError("unsupported message category")
            client_message_id = str(data.get("clientMessageId") or "")[:96]
            if client_message_id and client_message_id in self.seen_client_messages:
                await self.send(ws, {
                    "type": "delivery", "kind": category,
                    "messageId": self.seen_client_messages[client_message_id],
                    "clientMessageId": client_message_id, "timestamp": utc_now(),
                })
                return
            message_id = self.new_id("msg")
            message = {
                "id": message_id,
                "category": category,
                "text": str(data.get("text") or category.replace("_", " "))[:240],
                "timestamp": utc_now(),
                "acknowledged": False,
                "resolved": False,
                "requiresAcknowledgement": True,
                "location": ({"lat": self.latest["lat"], "lon": self.latest["lon"]} if self.latest else None),
            }
            self.messages[message_id] = message
            incident = None
            if category in {"SOS", "POSSIBLE_INCIDENT"} and message["location"]:
                incident_id = self.new_id("incident")
                incident = {
                    "id": incident_id,
                    "messageId": message_id,
                    "category": category,
                    "timestamp": message["timestamp"],
                    **message["location"],
                }
                self.incidents[incident_id] = incident
                message["incidentId"] = incident_id
            if client_message_id:
                self.seen_client_messages[client_message_id] = message_id
            await self.broadcast(self.viewers, {"type": "crew_message", "message": message, "incident": incident})
            await self.send(ws, {
                "type": "delivery", "kind": category, "messageId": message_id,
                "clientMessageId": client_message_id, "timestamp": utc_now(),
            })
            if self.status_request:
                request_id = self.status_request["id"]
                await self.broadcast_all({"type": "status_response", "requestId": request_id, "category": category, "clearAfterMs": 2000})
                asyncio.create_task(self.clear_status_request(request_id, 2.0))
            return

        if kind == "capabilities":
            await self.broadcast(self.viewers, {"type": "capabilities", "capabilities": data.get("capabilities", {}), "timestamp": utc_now()})
            return
        if kind == "pong":
            return
        raise ValueError("unsupported tracker message")

    async def clear_status_request(self, request_id: str, delay: float = 0) -> None:
        if delay:
            await asyncio.sleep(delay)
        if self.status_request and self.status_request.get("id") == request_id:
            self.status_request = None
            await self.broadcast_all({"type": "status_request_cleared", "requestId": request_id, "timestamp": utc_now()})

    async def viewer_message(self, ws: web.WebSocketResponse, data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == "team_ack":
            message_id = str(data.get("messageId") or "")
            message = self.messages.get(message_id)
            if not message:
                raise ValueError("message not found")
            message["acknowledged"] = True
            message["acknowledgedAt"] = utc_now()
            payload = {"type": "team_ack", "message": message}
            await self.broadcast_all(payload)
            return

        if kind == "resolve":
            message = self.messages.get(str(data.get("messageId") or ""))
            if not message:
                raise ValueError("message not found")
            message["resolved"] = True
            message["resolvedAt"] = utc_now()
            await self.broadcast_all({"type": "resolved", "message": message})
            return

        if kind == "delete_incident":
            incident_id = str(data.get("incidentId") or "")
            if incident_id not in self.incidents:
                raise ValueError("incident not found")
            self.incidents.pop(incident_id)
            await self.broadcast_all({"type": "incident_deleted", "incidentId": incident_id, "timestamp": utc_now()})
            return

        if kind == "service_set":
            if not finite(data.get("lat")) or not finite(data.get("lon")):
                raise ValueError("service location invalid")
            diameter = min(500.0, max(5.0, float(data.get("diameter") or self.settings["serviceDiameter"])))
            self.service = {"lat": float(data["lat"]), "lon": float(data["lon"]), "diameter": diameter, "updatedAt": utc_now()}
            self.settings["serviceDiameter"] = diameter
            await self.broadcast_all({"type": "service", "service": self.service})
            return

        if kind == "service_remove":
            self.service = None
            await self.broadcast_all({"type": "service", "service": None})
            return

        if kind == "settings_update":
            candidate = data.get("settings")
            if not isinstance(candidate, dict):
                raise ValueError("settings object required")
            numeric_limits = {
                "serviceDiameter": (5, 500), "serviceConfirmSeconds": (1, 120),
                "serviceHysteresisMeters": (0, 100), "noiseThreshold": (1, 100),
                "noiseDurationSeconds": (1, 120), "impactThresholdG": (1.2, 12),
                "impactCooldownSeconds": (3, 300),
            }
            for key, (low, high) in numeric_limits.items():
                if key in candidate and finite(candidate[key]):
                    self.settings[key] = min(high, max(low, float(candidate[key])))
            for key in ("notificationSound", "alarmSound"):
                if candidate.get(key) in {"chime", "soft", "radio", "urgent", "siren", "pulse"}:
                    self.settings[key] = candidate[key]
            if "soundEnabled" in candidate:
                self.settings["soundEnabled"] = bool(candidate["soundEnabled"])
            await self.broadcast_all({"type": "settings", "settings": self.settings})
            return

        if kind == "vehicle_update":
            preset = str(data.get("preset") or "CUSTOM").upper()[:12]
            initials = clean_initials(data.get("initials") or preset)
            color = str(data.get("color") or "#6b7280")
            if len(color) != 7 or not color.startswith("#"):
                color = "#6b7280"
            self.vehicle = {"preset": preset, "initials": initials, "color": color}
            await self.broadcast_all({"type": "vehicle", "vehicle": self.vehicle})
            return

        if kind == "request_status":
            request_id = self.new_id("status")
            self.status_request = {"id": request_id, "timestamp": utc_now()}
            await self.broadcast_all({"type": "status_request", "request": self.status_request})
            return

        if kind == "new_session":
            self.latest = None
            self.history.clear()
            self.messages.clear()
            self.incidents.clear()
            self.seen_client_messages.clear()
            self.status_request = None
            await self.broadcast_all({"type": "new_session", "state": self.snapshot()})
            return

        if kind == "ping":
            await self.send(ws, {"type": "pong", "timestamp": utc_now()})
            return
        raise ValueError("unsupported viewer message")


async def create_app(testing: bool = False) -> web.Application:
    app = web.Application(client_max_size=256 * 1024)
    app["hub"] = VehicleHub()
    app["testing"] = testing

    async def health(_: web.Request) -> web.Response:
        hub: VehicleHub = app["hub"]
        return web.json_response({
            "ok": True, "version": VERSION, "time": utc_now(),
            "trackers": len(hub.trackers), "viewers": len(hub.viewers),
        })

    def valid_token(role: str, token: str) -> bool:
        env_name = "TRACKER_TOKEN" if role == "tracker" else "VIEWER_TOKEN"
        expected = os.getenv(env_name) or ("tracker-demo" if role == "tracker" else "viewer-demo")
        return secrets.compare_digest(token, expected)

    async def config(request: web.Request) -> web.Response:
        role = request.query.get("role", "")
        token = request.query.get("token", "")
        if role not in {"tracker", "viewer"} or not valid_token(role, token):
            raise web.HTTPUnauthorized(text="Invalid role or token")
        return web.json_response({"version": VERSION, "mapTilerKey": os.getenv("MAPTILER_KEY", "")})

    async def websocket(request: web.Request) -> web.StreamResponse:
        role = request.query.get("role", "")
        token = request.query.get("token", "")
        if role not in {"tracker", "viewer"} or not valid_token(role, token):
            raise web.HTTPUnauthorized(text="Invalid role or token")
        ws = web.WebSocketResponse(heartbeat=25, receive_timeout=90, max_msg_size=64 * 1024)
        await ws.prepare(request)
        hub: VehicleHub = app["hub"]
        group = hub.trackers if role == "tracker" else hub.viewers
        group.add(ws)
        await hub.send(ws, hub.snapshot())
        await hub.connection_status()
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        if not isinstance(data, dict):
                            raise ValueError("message must be an object")
                        if role == "tracker":
                            await hub.tracker_message(ws, data)
                        else:
                            await hub.viewer_message(ws, data)
                    except (ValueError, TypeError, json.JSONDecodeError) as exc:
                        await hub.send(ws, {"type": "error", "message": str(exc)[:240]})
                elif msg.type in {WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED}:
                    break
        finally:
            group.discard(ws)
            await hub.connection_status()
        return ws

    async def index(_: web.Request) -> web.FileResponse:
        return web.FileResponse(PUBLIC / "index.html")

    app.router.add_get("/health", health)
    app.router.add_get("/api/config", config)
    app.router.add_get("/ws", websocket)
    app.router.add_get("/", index)
    app.router.add_static("/public", PUBLIC, show_index=False)
    return app


def main() -> None:
    port = int(os.getenv("PORT", "10000"))
    web.run_app(create_app(), host="0.0.0.0", port=port, print=lambda *args: print(*args, flush=True))


if __name__ == "__main__":
    main()
