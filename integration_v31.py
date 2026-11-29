import asyncio
import json
import os

from aiohttp import ClientSession, WSMsgType


BASE = os.environ.get("TEST_BASE", "http://127.0.0.1:3100")


async def recv_type(ws, wanted, *, predicate=lambda _: True, timeout=6):
    async def receive():
        while True:
            message = await ws.receive()
            if message.type != WSMsgType.TEXT:
                raise AssertionError(f"WebSocket closed before {wanted}: {message.type}")
            data = json.loads(message.data)
            if data.get("type") == wanted and predicate(data):
                return data
    return await asyncio.wait_for(receive(), timeout)


async def authenticate(ws, role, token):
    await ws.send_json({"type": "auth", "role": role, "room": "integration", "token": token})
    await recv_type(ws, "auth_ok")
    return await recv_type(ws, "room_state")


async def main():
    async with ClientSession() as session:
        async with session.get(f"{BASE}/healthz") as response:
            payload = await response.json()
            assert response.status == 200 and payload["ok"] is True
        viewer = await session.ws_connect(f"{BASE.replace('http', 'ws', 1)}/ws")
        await authenticate(viewer, "viewer", "viewer-test")
        tracker = await session.ws_connect(f"{BASE.replace('http', 'ws', 1)}/ws")
        tracker_state = await authenticate(tracker, "tracker", "tracker-test")
        assert tracker_state["vehicle_identity"]["initials"] == "EE"

        await viewer.send_json({"type": "vehicle_identity_update", "vehicle_identity": {"preset": "CUSTOM", "initials": "T7"}})
        viewer_identity = await recv_type(viewer, "vehicle_identity_updated")
        tracker_identity = await recv_type(tracker, "vehicle_identity_updated")
        assert viewer_identity["vehicle_identity"]["initials"] == tracker_identity["vehicle_identity"]["initials"] == "T7"

        await viewer.send_json({"type": "request_status"})
        request_event = await recv_type(viewer, "event_created", predicate=lambda item: item["event"]["kind"] == "status_request")
        await recv_type(tracker, "control_message", predicate=lambda item: item.get("control") == "request_status")

        ok_id = "crew_ok:integration"
        await tracker.send_json({"type": "crew_event", "event_id": ok_id, "kind": "crew_ok"})
        await recv_type(tracker, "event_delivery", predicate=lambda item: item.get("event_id") == ok_id)
        await recv_type(viewer, "event_created", predicate=lambda item: item["event"]["id"] == ok_id)
        await viewer.send_json({"type": "event_action", "event_id": ok_id, "action": "acknowledge"})
        ok_update = await recv_type(viewer, "event_updated", predicate=lambda item: item["event"]["id"] == ok_id)
        assert ok_update["event"]["acknowledged_ms"] and ok_update["event"]["resolved_ms"] is None
        team_ack = await recv_type(tracker, "team_acknowledgement", predicate=lambda item: item["event"]["id"] == ok_id)
        assert team_ack["event"]["acknowledged_by"] == "team"

        await tracker.close()
        tracker = await session.ws_connect(f"{BASE.replace('http', 'ws', 1)}/ws")
        reconnect_state = await authenticate(tracker, "tracker", "tracker-test")
        persisted_ok = next(event for event in reconnect_state["events"] if event["id"] == ok_id)
        assert persisted_ok["acknowledged_ms"] and persisted_ok["acknowledged_by"] == "team"

        cleared = await recv_type(viewer, "event_updated", predicate=lambda item: item["event"]["id"] == request_event["event"]["id"], timeout=5)
        assert cleared["action"] == "answered" and cleared["event"]["resolved_ms"]

        sos_id = "crew_sos:integration"
        await tracker.send_json({"type": "crew_event", "event_id": sos_id, "kind": "crew_sos"})
        await recv_type(tracker, "event_delivery", predicate=lambda item: item.get("event_id") == sos_id)
        await recv_type(viewer, "event_created", predicate=lambda item: item["event"]["id"] == sos_id)
        await viewer.send_json({"type": "event_action", "event_id": sos_id, "action": "delete_marker"})
        marker_update = await recv_type(viewer, "event_updated", predicate=lambda item: item["event"]["id"] == sos_id)
        assert marker_update["event"]["marker_deleted_ms"]
        assert marker_update["event"]["acknowledged_ms"] is None and marker_update["event"]["resolved_ms"] is None

        await tracker.close()
        await viewer.close()
        print("integration: health, auth, shared identity, request clearing, acknowledgement and marker deletion passed")


if __name__ == "__main__":
    asyncio.run(main())
