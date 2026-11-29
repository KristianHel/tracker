import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import app


class FakeSocket:
    closed = False

    def __init__(self):
        self.messages = []

    async def send_str(self, value):
        self.messages.append(json.loads(value))


class V31CoreTests(unittest.TestCase):
    def setUp(self):
        app.ROOMS.clear()

    def test_position_filter_and_session_history_are_preserved(self):
        room = app.get_room("test")
        with patch("app.now_ms", side_effect=[1000, 2000, 3000, 4000]):
            accepted, reason, first = app.add_position(room, {"lat": 60.0, "lon": 24.0, "accuracy": 3, "speed_mps": 0, "gps_time_ms": 1000})
            self.assertTrue(accepted)
            accepted, reason, second = app.add_position(room, {"lat": 60.000001, "lon": 24.000001, "accuracy": 3, "speed_mps": 0, "gps_time_ms": 2000})
            self.assertFalse(accepted)
            self.assertEqual(reason, "stationary_drift")
            self.assertEqual(first.seq, second.seq)
        old_id = room.current.id
        room.start_new_session()
        self.assertNotEqual(old_id, room.current.id)
        self.assertEqual(len(room.history), 1)

    def test_vehicle_identity_is_validated_and_shared_in_room_state(self):
        room = app.get_room("identity")
        app.update_vehicle_identity(room, {"vehicle_identity": {"preset": "OS"}})
        self.assertEqual(room.vehicle_identity["initials"], "OS")
        self.assertEqual(app.room_state_payload(room)["vehicle_identity"]["color"], "#00a9e0")
        app.update_vehicle_identity(room, {"vehicle_identity": {"preset": "CUSTOM", "initials": "x7"}})
        self.assertEqual(room.vehicle_identity["initials"], "X7")
        with self.assertRaises(ValueError):
            app.update_vehicle_identity(room, {"vehicle_identity": {"preset": "CUSTOM", "initials": "BAD!"}})

    def test_deleting_marker_does_not_acknowledge_or_resolve_alarm(self):
        room = app.get_room("incident")
        event = app.make_event(room, "crew_sos", "crew", event_id="crew_sos:test")
        ws = FakeSocket()
        asyncio.run(app.handle_event_action(ws, room, {"event_id": event.id, "action": "delete_marker"}))
        self.assertIsNotNone(event.marker_deleted_ms)
        self.assertIsNone(event.acknowledged_ms)
        self.assertIsNone(event.resolved_ms)
        self.assertEqual(ws.messages, [])

    def test_acknowledgement_is_independent_from_resolution(self):
        room = app.get_room("events")
        event = app.make_event(room, "crew_ok", "crew", event_id="crew_ok:test")
        ws = FakeSocket()
        asyncio.run(app.handle_event_action(ws, room, {"event_id": event.id, "action": "acknowledge"}))
        self.assertIsNotNone(event.acknowledged_ms)
        self.assertIsNone(event.resolved_ms)
        self.assertEqual(event.acknowledged_by, "team")

    def test_status_request_is_cleared_after_crew_response(self):
        room = app.get_room("request")
        request = app.make_event(room, "status_request", "team")
        response = app.make_event(room, "crew_ok", "crew")

        async def run():
            with patch("app.asyncio.sleep", new=AsyncMock(return_value=None)):
                await app.clear_answered_status_requests(room, response)

        asyncio.run(run())
        self.assertIsNotNone(request.resolved_ms)
        self.assertEqual(request.detail, "Answered by CREW OK")

    def test_service_transition_logic_is_preserved(self):
        room = app.get_room("service")
        room.service.update({"lat": 60.0, "lon": 24.0, "diameter_m": 20, "confirm_seconds": 0, "hysteresis_m": 1})
        room.last_raw = {"lat": 60.001, "lon": 24.0, "speed_mps": 0}
        self.assertIsNone(app.evaluate_service(room))
        self.assertIsNone(app.evaluate_service(room))
        self.assertFalse(room.service_inside)
        room.last_raw = {"lat": 60.0, "lon": 24.0, "speed_mps": 0}
        self.assertIsNone(app.evaluate_service(room))
        event = app.evaluate_service(room)
        self.assertEqual(event.kind, "service_arrival")


if __name__ == "__main__":
    unittest.main()
