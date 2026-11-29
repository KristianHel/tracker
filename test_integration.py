import time
import unittest

from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from app import create_app


async def receive_type(ws, wanted_type):
    for _ in range(10):
        message = await ws.receive(timeout=2)
        if message.type == WSMsgType.TEXT:
            payload = message.json()
            if payload.get("type") == wanted_type:
                return payload
    raise AssertionError(f"Did not receive message type {wanted_type}")


class TrackerIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_app("track-secret", "view-secret")))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def authenticate(self, role, token, room="test-stage"):
        ws = await self.client.ws_connect("/ws")
        await ws.send_json({"type": "auth", "role": role, "room": room, "token": token})
        auth = await receive_type(ws, "auth-ok")
        return ws, auth

    async def test_health_endpoint(self):
        response = await self.client.get("/healthz")
        self.assertEqual(response.status, 200)
        self.assertTrue((await response.json())["ok"])

    async def test_point_is_stored_and_broadcast(self):
        viewer, viewer_auth = await self.authenticate("viewer", "view-secret")
        tracker, _ = await self.authenticate("tracker", "track-secret")
        self.assertEqual(viewer_auth["history"], [])

        await tracker.send_json({
            "type": "point",
            "point": {
                "lat": 60.17,
                "lon": 24.94,
                "accuracy": 4.2,
                "speed": 20,
                "heading": 90,
                "gpsTimestamp": int(time.time() * 1000),
            },
        })
        received = await receive_type(viewer, "point")
        ack = await receive_type(tracker, "ack")
        self.assertEqual(received["point"]["lat"], 60.17)
        self.assertEqual(received["point"]["speed"], 20.0)
        self.assertIsInstance(received["point"]["serverReceivedAt"], int)
        self.assertEqual(ack["seq"], received["point"]["seq"])

        second_viewer, second_auth = await self.authenticate("viewer", "view-secret")
        self.assertEqual(len(second_auth["history"]), 1)
        await second_viewer.close()
        await viewer.close()
        await tracker.close()

    async def test_rejects_invalid_token(self):
        ws = await self.client.ws_connect("/ws")
        await ws.send_json({"type": "auth", "role": "viewer", "room": "test", "token": "wrong"})
        message = await ws.receive(timeout=2)
        self.assertEqual(message.type, WSMsgType.CLOSE)
        self.assertEqual(ws.close_code, 4003)


if __name__ == "__main__":
    unittest.main()
