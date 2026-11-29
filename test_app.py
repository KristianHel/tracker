import asyncio
import unittest
from unittest.mock import patch

import app


class CoreTests(unittest.TestCase):
    def setUp(self):
        app.ROOMS.clear()

    def test_haversine(self):
        self.assertAlmostEqual(app.haversine_m(0, 0, 0, 0), 0, places=4)
        self.assertTrue(110_000 < app.haversine_m(0, 0, 1, 0) < 112_000)

    def test_room_validation(self):
        self.assertEqual(app.safe_room("rally_1.test"), "rally_1.test")
        self.assertIsNone(app.safe_room("bad room"))
        self.assertIsNone(app.safe_room(""))

    def test_position_filter_and_session(self):
        room = app.get_room("test")
        with patch("app.now_ms", side_effect=[1000, 2000, 3000, 4000]):
            accepted, reason, first = app.add_position(room, {"lat": 60.0, "lon": 24.0, "accuracy": 3, "speed_mps": 0, "gps_time_ms": 1000})
            self.assertTrue(accepted)
            self.assertEqual(reason, "accepted")
            accepted, reason, second = app.add_position(room, {"lat": 60.000001, "lon": 24.000001, "accuracy": 3, "speed_mps": 0, "gps_time_ms": 2000})
            self.assertFalse(accepted)
            self.assertEqual(reason, "stationary_drift")
            self.assertEqual(first.seq, second.seq)
        old_id = room.current.id
        room.start_new_session()
        self.assertNotEqual(old_id, room.current.id)
        self.assertEqual(len(room.history), 1)

    def test_service_transition(self):
        room = app.get_room("service")
        room.service.update({"lat": 60.0, "lon": 24.0, "diameter_m": 20, "confirm_seconds": 0, "hysteresis_m": 1})
        room.last_raw = {"lat": 60.001, "lon": 24.0, "speed_mps": 0}
        self.assertIsNone(app.evaluate_service(room))
        self.assertIsNone(app.evaluate_service(room))
        self.assertFalse(room.service_inside)
        room.last_raw = {"lat": 60.0, "lon": 24.0, "speed_mps": 0}
        self.assertIsNone(app.evaluate_service(room))
        event = app.evaluate_service(room)
        self.assertIsNotNone(event)
        self.assertEqual(event.kind, "service_arrival")

    def test_event_action_state_machine(self):
        room = app.get_room("events")
        event = app.make_event(room, "crew_sos", "crew", event_id="crew_sos:test")

        class FakeSocket:
            closed = False
            def __init__(self): self.messages = []
            async def send_str(self, value): self.messages.append(value)

        ws = FakeSocket()
        asyncio.run(app.handle_event_action(ws, room, {"event_id": event.id, "action": "acknowledge"}))
        self.assertIsNotNone(event.acknowledged_ms)
        self.assertIsNone(event.resolved_ms)
        asyncio.run(app.handle_event_action(ws, room, {"event_id": event.id, "action": "resolve"}))
        self.assertIsNotNone(event.resolved_ms)


if __name__ == "__main__":
    unittest.main()
