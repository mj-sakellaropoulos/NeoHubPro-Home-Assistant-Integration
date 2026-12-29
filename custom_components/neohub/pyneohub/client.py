"""NeoHubPro WebSocket client library."""

from __future__ import annotations

import asyncio
import json
import logging
from uuid import uuid4
from collections.abc import Callable
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

VIRTUAL_FLAGS = {"open": 1, "tamper": 2, "fault": 4, "low_battery": 8, "ac_trouble": 16, "masked": 32}

RECONNECT_INTERVAL = 10
MAX_RECONNECT_INTERVAL = 300


class NeoHubError(Exception):
    """Base exception for NeoHubPro client."""


class NeoHubConnectionError(NeoHubError):
    """Connection error."""


class NeoHubClient:
    """WebSocket client for NeoHubPro."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        ssl: bool = False,
        access_token: str | None = None,
    ) -> None:
        """Initialize the client.
        
        Args:
            host: Hostname or IP address
            port: Port number
            ssl: Use SSL/TLS
            access_token: Optional bearer token for authentication
        """
        self.host = host
        self.port = port
        self.ssl = ssl
        self.access_token = access_token
        
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._state: dict[str, Any] = {}
        self._connected = False
        self._listen_task: asyncio.Task | None = None
        self._reconnect_task: asyncio.Task | None = None
        self.capabilities: set[str] = set()
        self._pending: dict[str, asyncio.Future[None]] = {}
        self._shutdown = False
        
        # Callbacks
        self._on_activity: list[Callable[[str, dict[str, Any]], None]] = []
        self._on_devices: list[Callable[[], None]] = []
        self._on_pgms: list[Callable[[], None]] = []
        self._on_virtual_zones: list[Callable[[], None]] = []
        self._on_connect: list[Callable[[], None]] = []
        self._on_disconnect: list[Callable[[], None]] = []
        self._on_full_state: list[Callable[[dict[str, Any]], None]] = []
        self._on_partition_update: list[Callable[[dict[str, Any]], None]] = []
        self._on_zone_update: list[Callable[[dict[str, Any]], None]] = []
        self._on_error: list[Callable[[str], None]] = []

    @property
    def connected(self) -> bool:
        """Return True if connected to WebSocket."""
        return self._connected

    @property
    def state(self) -> dict[str, Any]:
        """Return the current state dictionary keyed by session_id."""
        return self._state

    @property
    def ws_url(self) -> str:
        """Return the WebSocket URL."""
        scheme = "wss" if self.ssl else "ws"
        return f"{scheme}://{self.host}:{self.port}/api/ws"

    def register_activity_callback(self, callback: Callable[[str, dict[str, Any]], None]) -> Callable[[], None]:
        """Subscribe only to live events, never restored history."""
        self._on_activity.append(callback)
        return lambda: self._on_activity.remove(callback)

    def register_devices_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._on_devices.append(callback)
        return lambda: self._on_devices.remove(callback)

    def _devices_changed(self) -> None:
        for callback in tuple(self._on_devices):
            try:
                callback()
            except Exception:
                _LOGGER.exception("Error in device callback")

    def register_pgms_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._on_pgms.append(callback)
        return lambda: self._on_pgms.remove(callback)

    def _pgms_changed(self) -> None:
        for callback in tuple(self._on_pgms):
            try:
                callback()
            except Exception:
                _LOGGER.exception("Error in PGM callback")

    def register_virtual_zones_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._on_virtual_zones.append(callback)
        return lambda: self._on_virtual_zones.remove(callback)

    def _virtual_zones_changed(self) -> None:
        for callback in tuple(self._on_virtual_zones):
            try:
                callback()
            except Exception:
                _LOGGER.exception("Error in virtual zone callback")

    def register_connection_callback(
        self, callback: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a callback for connection events.
        
        Returns:
            A function to unregister the callback
        """
        self._on_connect.append(callback)
        return lambda: self._on_connect.remove(callback)

    def register_disconnection_callback(
        self, callback: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a callback for disconnection events.
        
        Returns:
            A function to unregister the callback
        """
        self._on_disconnect.append(callback)
        return lambda: self._on_disconnect.remove(callback)

    def register_full_state_callback(
        self, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register a callback for full_state messages.
        
        Returns:
            A function to unregister the callback
        """
        self._on_full_state.append(callback)
        return lambda: self._on_full_state.remove(callback)

    def register_partition_update_callback(
        self, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register a callback for partition_update messages.
        
        Returns:
            A function to unregister the callback
        """
        self._on_partition_update.append(callback)
        return lambda: self._on_partition_update.remove(callback)

    def register_zone_update_callback(
        self, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register a callback for zone_update messages.
        
        Returns:
            A function to unregister the callback
        """
        self._on_zone_update.append(callback)
        return lambda: self._on_zone_update.remove(callback)

    def register_error_callback(
        self, callback: Callable[[str], None]
    ) -> Callable[[], None]:
        """Register a callback for error messages.
        
        Returns:
            A function to unregister the callback
        """
        self._on_error.append(callback)
        return lambda: self._on_error.remove(callback)

    async def connect(self, _from_reconnect: bool = False) -> bool:
        """Connect to the WebSocket server and request initial state."""
        self._shutdown = False

        # Cancel any stale reconnect task before starting a fresh connection,
        # but only when called externally (not from within _reconnect itself).
        if not _from_reconnect:
            if self._reconnect_task is not None and not self._reconnect_task.done():
                self._reconnect_task.cancel()
                self._reconnect_task = None

        # Clean up any leftover session from a previous attempt.
        if self._session is not None and not self._session.closed:
            await self._session.close()
            self._session = None

        try:
            self._session = aiohttp.ClientSession()
            headers: dict[str, str] = {}
            if self.access_token:
                headers["Authorization"] = f"Bearer {self.access_token}"

            self._ws = await asyncio.wait_for(
                self._session.ws_connect(
                    self.ws_url,
                    headers=headers,
                    heartbeat=30,
                ),
                timeout=10,
            )
            self._connected = True

            for callback in self._on_connect:
                callback()

            await self._send({"type": "get_full_state"})

            self._listen_task = asyncio.create_task(self._listen())

            _LOGGER.info("Connected to NeoHubPro at %s:%s", self.host, self.port)
            return True

        except Exception as err:
            _LOGGER.error("Failed to connect to NeoHubPro: %s", err)
            await self._cleanup()
            raise NeoHubConnectionError(f"Connection failed: {err}") from err

    async def disconnect(self) -> None:
        """Disconnect from the WebSocket server."""
        self._shutdown = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None
        if self._listen_task is not None:
            self._listen_task.cancel()
            self._listen_task = None
        await self._cleanup()

    async def _cleanup(self) -> None:
        """Clean up the WebSocket and HTTP session."""
        self.capabilities.clear()
        for future in self._pending.values():
            if not future.done():
                future.set_exception(NeoHubConnectionError("Disconnected. Check panel state before retrying."))
        self._pending.clear()
        was_connected = self._connected
        self._connected = False

        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        self._ws = None

        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

        if was_connected:
            self._virtual_zones_changed()
            self._pgms_changed()
            self._devices_changed()
            for callback in self._on_disconnect:
                try:
                    callback()
                except Exception:
                    _LOGGER.exception("Error in disconnection callback")

    async def _send(self, data: dict[str, Any]) -> None:
        """Send a JSON message over the WebSocket."""
        if self._ws is not None and not self._ws.closed:
            await self._ws.send_json(data)
        else:
            _LOGGER.warning("Cannot send message, WebSocket not connected")

    async def _listen(self) -> None:
        """Listen for incoming WebSocket messages."""
        try:
            assert self._ws is not None
            async for msg in self._ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        self._handle_message(data)
                    except json.JSONDecodeError:
                        _LOGGER.error("Invalid JSON received: %s", msg.data)
                    except Exception:
                        _LOGGER.exception("Error handling message")
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    _LOGGER.error("WebSocket error: %s", self._ws.exception())
                    break
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.CLOSED,
                ):
                    _LOGGER.warning(
                        "WebSocket closed by server (code=%s)",
                        getattr(msg, 'data', 'N/A'),
                    )
                    break
        except asyncio.CancelledError:
            return
        except Exception:
            _LOGGER.exception("WebSocket listen error")

        await self._cleanup()
        if not self._shutdown:
            self._reconnect_task = asyncio.create_task(self._reconnect())

    async def _reconnect(self) -> None:
        """Reconnect with exponential backoff."""
        interval = RECONNECT_INTERVAL
        try:
            while not self._shutdown:
                _LOGGER.warning(
                    "NeoHubPro disconnected. Reconnecting in %s seconds...", interval
                )
                await asyncio.sleep(interval)
                if self._shutdown:
                    return
                try:
                    if await self.connect(_from_reconnect=True):
                        return
                except NeoHubConnectionError:
                    pass
                interval = min(interval * 2, MAX_RECONNECT_INTERVAL)
        except asyncio.CancelledError:
            _LOGGER.debug("Reconnect task cancelled")

    def _handle_message(self, data: dict[str, Any]) -> None:
        """Handle an incoming WebSocket message."""
        msg_type = data.get("type")

        if msg_type == "command_result":
            future = self._pending.get(data.get("request_id"))
            if future is not None and not future.done():
                if data.get("success") is True:
                    future.set_result(None)
                else:
                    future.set_exception(NeoHubError(data.get("message") or "Command rejected"))
        elif msg_type == "full_state":
            self.capabilities = set(data.get("capabilities", []))
            self._handle_full_state(data)
            self._virtual_zones_changed()
            self._pgms_changed()
            self._devices_changed()
        elif msg_type == "devices_update":
            session = self._state.get(data.get("session_id"))
            devices = data.get("devices")
            if session is not None and isinstance(devices, list):
                session["devices"] = devices
                if isinstance(data.get("diagnostics"), dict):
                    session["diagnostics"] = data["diagnostics"]
                self._devices_changed()
        elif msg_type == "panel_activity":
            sid = data.get("session_id")
            activity = data.get("activity")
            if sid not in self._state or not isinstance(activity, dict):
                return
            diagnostics = self._state[sid].get("diagnostics")
            if activity.get("alarm_source") and isinstance(diagnostics, dict):
                diagnostics["last_alarm"] = activity
                self._devices_changed()
            for listener in tuple(self._on_activity):
                try:
                    listener(sid, activity)
                except Exception:
                    _LOGGER.exception("Error in panel activity callback")
        elif msg_type == "pgms_update":
            session = self._state.get(data.get("session_id"))
            pgms = data.get("pgms")
            if session is not None and isinstance(pgms, list):
                session["pgms"] = pgms
                self._pgms_changed()
        elif msg_type == "virtual_zones_update":
            session = self._state.get(data.get("session_id"))
            zones = data.get("virtual_zones")
            if session is not None and isinstance(zones, list):
                session["virtual_zones"] = zones
                self._virtual_zones_changed()
        elif msg_type == "partition_update":
            self._handle_partition_update(data)
        elif msg_type == "zone_update":
            self._handle_zone_update(data)
        elif msg_type == "error":
            error_msg = data.get("message", "Unknown error")
            _LOGGER.error("NeoHubPro server error: %s", error_msg)
            for callback in self._on_error:
                try:
                    callback(error_msg)
                except Exception:
                    _LOGGER.exception("Error in error callback")
        else:
            _LOGGER.warning("Unknown message type '%s': %s", msg_type, data)

    def _handle_full_state(self, data: dict[str, Any]) -> None:
        """Process a full_state message."""
        self._state = {}
        for session in data.get("sessions", []):
            session_id = session.get("session_id")
            if session_id is None:
                _LOGGER.error("Session missing session_id: %s", session)
                continue
            self._state[session_id] = session

        _LOGGER.info(
            "Received full state: %d session(s), %d partition(s), %d zone(s)",
            len(self._state),
            sum(len(s.get("partitions", [])) for s in self._state.values()),
            sum(len(s.get("zones", [])) for s in self._state.values()),
        )

        for callback in self._on_full_state:
            try:
                callback(data)
            except Exception:
                _LOGGER.exception("Error in full_state callback")

    def _handle_partition_update(self, data: dict[str, Any]) -> None:
        """Process a partition_update message."""
        session_id = data.get("session_id")
        partition_number = data.get("partition_number")

        if session_id is None or partition_number is None:
            _LOGGER.error(
                "Received partition_update missing required fields. Data: %s",
                data,
            )
            return

        if session_id in self._state:
            for partition in self._state[session_id].get("partitions", []):
                if partition["partition_number"] == partition_number:
                    if "alarm_memory" in data:
                        partition["alarm_memory"] = data["alarm_memory"]
                    if "status" in data:
                        partition["status"] = data["status"]
                    break

        for callback in self._on_partition_update:
            try:
                callback(data)
            except Exception:
                _LOGGER.exception("Error in partition_update callback")

    def _handle_zone_update(self, data: dict[str, Any]) -> None:
        """Process a zone_update message."""
        session_id = data.get("session_id")
        zone_number = data.get("zone_number")

        if session_id is None or zone_number is None:
            _LOGGER.error(
                "Received zone_update missing required fields. Data: %s",
                data,
            )
            return

        if session_id in self._state:
            for zone in self._state[session_id].get("zones", []):
                if zone["zone_number"] == zone_number:
                    for key in ("in_alarm", "alarm_memory"):
                        if key in data:
                            zone[key] = data[key]
                    if "open" in data:
                        zone["open"] = data["open"]
                    if "bypassed" in data:
                        zone["bypassed"] = data["bypassed"]
                    if "partitions" in data:
                        zone["partitions"] = data["partitions"]
                    break

        for callback in self._on_zone_update:
            try:
                callback(data)
            except Exception:
                _LOGGER.exception("Error in zone_update callback")

    # ── Commands ────────────────────────────────────────────────────────

    async def _command(self, action: str, session_id: str, partition_number: int | None, **fields: Any) -> None:
        if not self.connected or not self._ws or self._ws.closed:
            raise NeoHubConnectionError("NeoHubPro is disconnected")
        if not {action, "command_result"} <= self.capabilities:
            raise NeoHubError("Update and restart NeoHubPro to enable this action")
        session = self.state.get(session_id, {})
        if action != "set_virtual_zone":
            if not any(p["partition_number"] == partition_number for p in session.get("partitions", [])):
                raise NeoHubError("Partition is unavailable")
            fields["partition_number"] = partition_number
        request_id = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            async with asyncio.timeout(30):
                await self._send({"type": action, "request_id": request_id,
                                  "session_id": session_id, **fields})
                await future
        except TimeoutError as exc:
            raise NeoHubError("Command timed out. Check panel state before retrying.") from exc
        except (aiohttp.ClientError, OSError) as exc:
            raise NeoHubConnectionError("Command delivery unconfirmed") from exc
        finally:
            self._pending.pop(request_id, None)
            if not future.done():
                future.cancel()

    async def set_pgm(self, session_id: str, partition: int, output: int, slots: list[int], on: bool) -> None:
        channels = self.state.get(session_id, {}).get("pgms", [])
        if type(on) is not bool or not slots or not any(
            c["partition_number"] == partition and c["output"] == output and c["slots"] == slots
            for c in channels
        ):
            raise NeoHubError("PGM unavailable or reassigned")
        await self._command("set_pgm", session_id, partition, output=output, slots=slots, on=on)

    async def set_virtual_zone(self, session_id: str, slot: int, zone_number: int, **flags: bool) -> None:
        if not flags or any(k not in VIRTUAL_FLAGS or not isinstance(v, bool) for k, v in flags.items()):
            raise NeoHubError("Specify at least one valid virtual zone flag")
        zones = self.state.get(session_id, {}).get("virtual_zones", [])
        if not any(z["slot"] == slot and z["zone_number"] == zone_number for z in zones):
            raise NeoHubError("Virtual zone mapping changed or unavailable")
        mask = sum(VIRTUAL_FLAGS[k] for k in flags)
        values = sum(VIRTUAL_FLAGS[k] for k, enabled in flags.items() if enabled)
        await self._command("set_virtual_zone", session_id, None, slot=slot,
                            zone_number=zone_number, mask=mask, values=values)

    async def bypass_zone(self, session_id: str, partition_number: int, zone_number: int,
                          bypass: bool, code: str | None = None) -> None:
        zones = self.state.get(session_id, {}).get("zones", [])
        if not any(z["zone_number"] == zone_number and partition_number in z.get("partitions", []) for z in zones):
            raise NeoHubError("Zone is not assigned to the selected partition")
        await self._command("bypass_zone", session_id, partition_number, zone_number=zone_number,
                            bypass=bypass, code=code or None)

    async def send_banner(self, session_id: str, partition_number: int, line1: str = "", line2: str = "",
                          keypad: int = 1, route: str = "both", duration: int = 5) -> None:
        if not (line1 + line2).strip():
            raise NeoHubError("Enter at least one banner line")
        await self._command("send_banner", session_id, partition_number, line1=line1, line2=line2,
                            keypad=keypad, route=route, duration=duration)

    async def buzzer(self, session_id: str, partition_number: int, pattern: int = 9,
                     keypad: int = 1, duration: int = 1) -> None:
        await self._command("buzzer", session_id, partition_number, pattern=pattern,
                            keypad=keypad, duration=duration if pattern else 0)

    async def arm_away(
        self, session_id: str, partition_number: int, code: str | None = None
    ) -> None:
        """Send an arm-away command."""
        await self._send(
            {
                "type": "arm_away",
                "session_id": session_id,
                "partition_number": partition_number,
                "code": code,
            }
        )

    async def arm_home(
        self, session_id: str, partition_number: int, code: str | None = None
    ) -> None:
        """Send an arm-home (stay) command."""
        await self._send(
            {
                "type": "arm_home",
                "session_id": session_id,
                "partition_number": partition_number,
                "code": code,
            }
        )

    async def arm_night(
        self, session_id: str, partition_number: int, code: str | None = None
    ) -> None:
        """Send an arm-night command."""
        await self._send(
            {
                "type": "arm_night",
                "session_id": session_id,
                "partition_number": partition_number,
                "code": code,
            }
        )

    async def disarm(
        self, session_id: str, partition_number: int, code: str | None = None
    ) -> None:
        """Send a disarm command."""
        await self._send(
            {
                "type": "disarm",
                "session_id": session_id,
                "partition_number": partition_number,
                "code": code,
            }
        )
