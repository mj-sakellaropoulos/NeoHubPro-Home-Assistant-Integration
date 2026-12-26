"""Home Assistant entity, coordinator and config-entry regression coverage."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, call, patch

from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components import neohub
from custom_components.neohub import alarm_control_panel, binary_sensor, config_flow, coordinator
from custom_components.neohub.const import DOMAIN, SIGNAL_CONNECTION_STATE, SIGNAL_STATE_UPDATED
from custom_components.neohub.pyneohub import NeoHubConnectionError


def snapshot():
    return {"type": "full_state", "sessions": [
        {"session_id": "BENCH", "name": "Bench",
         "partitions": [{"partition_number": 1, "name": "House", "status": "disarmed"}],
         "zones": [{"zone_number": number, "name": f"Contact {number}", "device_class": "door",
                    "open": False, "bypassed": False, "partitions": [1]}
                   for number in (1, 10, 11)]}
    ]}


class EntityTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = SimpleNamespace(data={})
        self.entry = SimpleNamespace(entry_id="test", async_on_unload=Mock())
        self.hub = coordinator.NeoHubCoordinator(self.hass, "example.invalid", 8080, False)
        self.hass.data[DOMAIN] = {"test": self.hub}
        self.hub.client._handle_message(snapshot())
        panels, self.zones = [], []
        await alarm_control_panel.async_setup_entry(self.hass, self.entry, panels.extend)
        await binary_sensor.async_setup_entry(self.hass, self.entry, self.zones.extend)
        self.panel, = panels

    @patch.object(binary_sensor.dr, "async_get")
    async def test_discover_device_restore_move_and_remove(self, registry):
        registry.return_value.async_get_or_create.return_value.id = "parent"
        client = self.hub.client
        client._connected = True
        device = {"device_id": "Corbus-AA1122", "device_type": "Keypad", "bus": "Corbus",
                  "slot": 1, "trouble": True, "tamper": True, "supervision_loss": None}
        def update(*items):
            client._handle_message({"type": "devices_update", "session_id": "BENCH", "devices": list(items)})

        update(device)
        trouble, tamper, loss = self.zones[3:]
        self.assertEqual(trouble.device_info.via_device_id, "parent")
        self.assertTrue(tamper.is_on)
        self.assertIsNone(loss.is_on)
        update(dict(device, slot=2, trouble=False, tamper=False))
        self.assertEqual(len(self.zones), 6)
        self.assertFalse(tamper.is_on)
        self.assertEqual(trouble.extra_state_attributes["slot"], 2)
        update()
        self.assertFalse(trouble.available)
        update(dict(device, bus="PowerG", device_id="PowerG-BB1122", low_battery=True))
        self.assertEqual(len(self.zones), 10)
        self.assertTrue(self.zones[-1].is_on)
        self.assertFalse(trouble.available)
        client._connected = False
        self.assertFalse(self.zones[-1].available)

    async def test_bench_entity_identity_and_device_grouping(self):
        self.assertEqual(self.panel.unique_id, "BENCH_partition_1")
        self.assertEqual(self.panel.alarm_state.value, "disarmed")
        self.assertEqual([z.unique_id for z in self.zones], ["BENCH_zone_1", "BENCH_zone_10", "BENCH_zone_11"])
        for entity in [self.panel, *self.zones]:
            self.assertEqual(entity.device_info.identifiers, {(DOMAIN, "BENCH")})
            self.assertFalse(entity.available)
        for zone in self.zones:
            self.assertEqual(zone.device_class.value, "door")
            self.assertFalse(zone.is_on)
        with patch.object(self.hub.client, "_connected", True):
            self.assertTrue(all(e.available for e in [self.panel, *self.zones]))

    async def test_zone_10_contact_and_partial_bypass_updates(self):
        zone = self.zones[1]
        with patch.object(type(zone), "async_write_ha_state") as write:
            zone._handle_update({"open": True})
            self.assertTrue(zone.is_on)
            zone._handle_update({"bypassed": True})
            self.assertTrue(zone.is_on)
            self.assertEqual(zone.extra_state_attributes, {"bypassed": True, "partitions": [1]})
            zone._handle_update({"open": False, "partitions": [1, 2]})
            self.assertFalse(zone.is_on)
            self.assertEqual(zone.extra_state_attributes, {"bypassed": True, "partitions": [1, 2]})
            self.assertEqual(write.call_count, 3)
        self.assertFalse(self.zones[0].is_on)

    async def test_partition_states_and_unknown_fallback(self):
        with patch.object(type(self.panel), "async_write_ha_state"):
            for status in ("armed_away", "armed_home", "armed_night", "arming", "pending", "triggered", "disarmed"):
                with self.subTest(status=status):
                    self.panel._handle_update({"status": status})
                    self.assertEqual(self.panel.alarm_state.value, status)
            self.panel._handle_update({"status": "future_status"})
            self.assertIsNone(self.panel.alarm_state)

    async def test_entity_commands_use_correct_partition_and_code(self):
        for command in ("arm_home", "arm_away", "arm_night", "disarm"):
            with self.subTest(command=command), patch.object(self.hub.client, command) as send:
                await getattr(self.panel, "async_alarm_" + command)("0001")
                send.assert_awaited_once_with("BENCH", 1, "0001")

    async def test_coordinator_registers_once_routes_refresh_and_unsubscribes(self):
        self.hub.async_setup()
        self.hub.async_setup()
        with patch.object(coordinator, "async_dispatcher_send") as dispatch:
            self.hub.client._handle_message(snapshot())
            signals = [args.args[1] for args in dispatch.call_args_list]
            self.assertEqual(signals, [f"{SIGNAL_STATE_UPDATED}_{key}" for key in
                                      ("partition_BENCH_1", "zone_BENCH_1", "zone_BENCH_10", "zone_BENCH_11")])
            dispatch.reset_mock()
            change = {"type": "zone_update", "session_id": "BENCH", "zone_number": 10, "open": True}
            partition = {"type": "partition_update", "session_id": "BENCH", "partition_number": 1, "status": "arming"}
            self.hub.client._handle_message(change)
            self.hub.client._handle_message(partition)
            self.hub._handle_connection()
            with self.assertLogs(coordinator.__name__, "WARNING"):
                self.hub._handle_disconnection()
            self.assertEqual(dispatch.call_args_list, [
                call(self.hass, f"{SIGNAL_STATE_UPDATED}_zone_BENCH_10", change),
                call(self.hass, f"{SIGNAL_STATE_UPDATED}_partition_BENCH_1", partition),
                call(self.hass, SIGNAL_CONNECTION_STATE, True),
                call(self.hass, SIGNAL_CONNECTION_STATE, False),
            ])
            await self.hub.async_shutdown()
            dispatch.reset_mock()
            self.hub.client._handle_message(snapshot())
            self.hub.client._handle_message(change)
            self.hub.client._handle_message(partition)
            dispatch.assert_not_called()


class StartupTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = {"host": "host.docker.internal", "port": 8080, "ssl": False}
        self.entry = Mock(entry_id="bench", data=self.data)
        self.hass = SimpleNamespace(data={}, config_entries=AsyncMock())
        factory = self.enterContext(patch.object(neohub, "NeoHubCoordinator", autospec=True))
        self.hub = factory.return_value
        self.hub.state = {"BENCH": snapshot()["sessions"][0]}
        self.hub.async_wait_for_state_update.return_value = False

    async def test_retry_then_stable_state_and_unload(self):
        self.hub.async_connect.side_effect = [False, True]
        self.hub.async_wait_for_state_update.side_effect = [True, False]
        with patch.object(neohub.asyncio, "sleep", new_callable=AsyncMock):
            self.assertTrue(await neohub.async_setup_entry(self.hass, self.entry))
        self.assertEqual(self.hub.async_connect.await_count, 2)
        self.assertEqual(self.hub.async_wait_for_state_update.await_count, 2)
        self.hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
            self.entry, [Platform.ALARM_CONTROL_PANEL, Platform.BINARY_SENSOR, Platform.SWITCH])
        self.assertIs(self.hass.data[DOMAIN]["bench"], self.hub)
        self.hass.config_entries.async_unload_platforms.return_value = True
        self.assertTrue(await neohub.async_unload_entry(self.hass, self.entry))
        self.assertNotIn("bench", self.hass.data[DOMAIN])
        self.hub.async_shutdown.assert_awaited_once()

    async def test_connection_exhaustion_cleans_up_before_ha_retry(self):
        self.hub.async_connect.return_value = False
        with patch.object(neohub.asyncio, "sleep", new_callable=AsyncMock), self.assertRaises(ConfigEntryNotReady):
            await neohub.async_setup_entry(self.hass, self.entry)
        self.assertEqual(self.hub.async_connect.await_count, 3)
        self.hub.async_shutdown.assert_awaited_once()
        self.hass.config_entries.async_forward_entry_setups.assert_not_awaited()

    async def test_empty_initial_state_defers_entity_setup(self):
        self.hub.async_connect.return_value = True
        self.hub.state = {}
        with patch.object(neohub, "INITIAL_STATE_TIMEOUT", 0), self.assertRaises(ConfigEntryNotReady):
            await neohub.async_setup_entry(self.hass, self.entry)
        self.hub.async_shutdown.assert_awaited_once()
        self.hass.config_entries.async_forward_entry_setups.assert_not_awaited()

    async def test_connection_probe_closes_temporary_client(self):
        flow = config_flow.NeoHubConfigFlow()
        with patch.object(config_flow, "NeoHubClient", autospec=True) as factory:
            self.assertTrue(await flow._test_connection(self.data))
            factory.assert_called_once_with(host="host.docker.internal", port=8080, ssl=False, access_token=None)
            factory.return_value.disconnect.assert_awaited_once()
            factory.return_value.connect.side_effect = NeoHubConnectionError("refused")
            self.assertFalse(await flow._test_connection(self.data))
