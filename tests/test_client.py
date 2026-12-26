"""Exercise the real client against a loopback-only WebSocket peer."""

import asyncio
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, call, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.neohub.pyneohub import client as lib


class ClientTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.frames = asyncio.Queue()
        self.peers = asyncio.Queue()

        async def accept(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            self.peers.put_nowait((ws, request.headers.get("Authorization")))
            async for frame in ws:
                self.frames.put_nowait(frame.json())
            return ws

        app = web.Application()
        app.router.add_get("/api/ws", accept)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.client = lib.NeoHubClient(self.server.host, self.server.port, access_token="fixture")
        self.addAsyncCleanup(self.client.disconnect)

    async def handshake(self):
        ws, token = await asyncio.wait_for(self.peers.get(), 3)
        self.assertEqual(token, "Bearer fixture")
        self.assertEqual(await asyncio.wait_for(self.frames.get(), 3), {"type": "get_full_state"})
        return ws

    async def test_command_contract_and_shutdown(self):
        events = []
        self.client.register_connection_callback(lambda: events.append("up"))
        self.client.register_disconnection_callback(lambda: events.append("down"))
        self.assertTrue(await self.client.connect())
        await self.handshake()
        for action in ("arm_away", "arm_home", "arm_night", "disarm"):
            with self.subTest(action=action):
                code = "4321" if action == "disarm" else None
                await getattr(self.client, action)("B", 2, code)
                self.assertEqual(await asyncio.wait_for(self.frames.get(), 3), {
                    "type": action, "session_id": "B", "partition_number": 2, "code": code,
                })
        await self.client.disconnect()
        await self.client.disconnect()
        self.assertFalse(self.client.connected)
        self.assertEqual(events, ["up", "down"])
        self.assertIsNone(self.client._reconnect_task)

    async def test_server_close_reconnects_and_requests_fresh_state(self):
        events = []
        self.client.register_connection_callback(lambda: events.append("up"))
        self.client.register_disconnection_callback(lambda: events.append("down"))
        with patch.object(lib, "RECONNECT_INTERVAL", 0), self.assertLogs(lib.__name__, "WARNING"):
            await self.client.connect()
            first = await self.handshake()
            await first.close()
            second = await self.handshake()
        self.assertIsNot(first, second)
        self.assertEqual(events, ["up", "down", "up"])
        self.assertTrue(self.client.connected)

    async def test_retry_backoff_is_bounded(self):
        connect = AsyncMock(side_effect=[lib.NeoHubConnectionError("offline")] * 6 + [True])
        with patch.object(self.client, "connect", connect), patch.object(
            lib.asyncio, "sleep", new_callable=AsyncMock
        ) as delay, self.assertLogs(lib.__name__, "WARNING"):
            await self.client._reconnect()
        self.assertEqual(delay.await_args_list, [call(n) for n in (10, 20, 40, 80, 160, 300, 300)])
        self.assertEqual(connect.await_count, 7)

    async def test_failed_connection_closes_session(self):
        with patch.object(lib.aiohttp.ClientSession, "ws_connect", AsyncMock(side_effect=OSError())), \
                self.assertLogs(lib.__name__, "ERROR"), self.assertRaises(lib.NeoHubConnectionError):
            await self.client.connect()
        self.assertFalse(self.client.connected)
        self.assertIsNone(self.client._session)
        self.assertIsNone(self.client._ws)

    async def test_bad_frames_and_callback_errors_do_not_break_listener(self):
        received = asyncio.Queue()
        errors = Mock()
        unregister = self.client.register_error_callback(errors)
        self.client.register_full_state_callback(Mock(side_effect=RuntimeError("consumer")))
        self.client.register_full_state_callback(received.put_nowait)
        await self.client.connect()
        ws = await self.handshake()
        snapshot = {"type": "full_state", "sessions": [{"session_id": "A"}]}
        with self.assertLogs(lib.__name__, "WARNING"):
            await ws.send_str("{")
            await ws.send_json({"type": "future_message"})
            await ws.send_json({"type": "error", "message": "Rejected"})
            await ws.send_json(snapshot)
            self.assertEqual(await asyncio.wait_for(received.get(), 3), snapshot)
        unregister()
        with self.assertLogs(lib.__name__, "ERROR"):
            self.client._handle_message({"type": "error"})
        errors.assert_called_once_with("Rejected")
        self.assertTrue(self.client.connected)

    async def test_same_zone_numbers_in_different_sessions_and_snapshot_replacement(self):
        emit = self.client._handle_message
        emit({"type": "full_state", "sessions": [
            {"session_id": sid, "zones": [{"zone_number": 1, "open": False, "partitions": [1]}],
             "partitions": [{"partition_number": 1, "status": "disarmed"}]}
            for sid in ("A", "B")
        ]})
        emit({"type": "zone_update", "session_id": "B", "zone_number": 1, "open": True})
        emit({"type": "zone_update", "session_id": "B", "zone_number": 1, "bypassed": True})
        emit({"type": "partition_update", "session_id": "A", "partition_number": 1, "status": "armed_home"})
        a, b = self.client.state["A"], self.client.state["B"]
        self.assertFalse(a["zones"][0]["open"])
        self.assertEqual(b["zones"][0], {"zone_number": 1, "open": True, "bypassed": True, "partitions": [1]})
        self.assertEqual(a["partitions"][0]["status"], "armed_home")
        self.assertEqual(b["partitions"][0]["status"], "disarmed")
        emit({"type": "full_state", "sessions": [{"session_id": "B", "zones": []}]})
        self.assertEqual(self.client.state, {"B": {"session_id": "B", "zones": []}})

    async def test_incomplete_updates_do_not_notify(self):
        callback = Mock()
        self.client.register_zone_update_callback(callback)
        self.client.register_partition_update_callback(callback)
        with self.assertLogs(lib.__name__, "ERROR"):
            self.client._handle_message({"type": "zone_update", "session_id": "A"})
            self.client._handle_message({"type": "partition_update", "partition_number": 1})
        callback.assert_not_called()

    async def test_ssl_url(self):
        self.assertEqual(lib.NeoHubClient("example.invalid", 443, ssl=True).ws_url,
                         "wss://example.invalid:443/api/ws")
