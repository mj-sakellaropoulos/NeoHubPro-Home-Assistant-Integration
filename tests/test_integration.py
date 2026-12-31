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

    @patch.object(binary_sensor.dr, "async_get")
    async def test_powerg_host_hierarchy(self, registry):
        def register(**info):
            return SimpleNamespace(id=next(iter(info["identifiers"]))[1])
        registry.return_value.async_get_or_create.side_effect = register
        keypad = dict(device_id="Corbus-A", device_type="Keypad", bus="Corbus",
                      integrated_host_address=461, is_powerg_host=True)
        sensor = dict(device_id="PowerG-B", device_type="Wireless zone", bus="PowerG",
                      parent_device_id="Corbus-A")
        def update(devices):
            self.hub.client._handle_message(dict(type="devices_update", session_id="BENCH", devices=devices))
        update([sensor, keypad])
        self.assertEqual(self.zones[-1].device_info.via_device_id, "BENCH_device_Corbus-A")
        update([sensor])
        self.assertEqual(self.zones[-1].device_info.via_device_id, "BENCH")
        update([dict(keypad, slot=2), sensor])
        self.assertEqual(len(self.zones), 10)
        self.assertEqual(self.zones[-1].device_info.via_device_id, "BENCH_device_Corbus-A")

    @patch.object(binary_sensor.dr, "async_get")
    async def test_powerg_metadata_preserves_identity_and_serial(self, registry):
        registry.return_value.async_get_or_create.return_value.id = "panel"
        item = dict(device_id="PowerG-A", bus="PowerG", device_type="Wireless zone")
        def update():
            self.hub.client._handle_message(dict(type="devices_update", session_id="BENCH", devices=[item]))
        update()
        trouble = self.zones[3]
        original_id = trouble.unique_id
        item.update(device_model="PG9945", powerg_id="101-0042", powerg_label_code="0614802A")
        update()
        self.assertEqual(len(self.zones), 7)
        self.assertEqual(trouble.unique_id, original_id)
        self.assertEqual(trouble.device_info.model, "PG9945")
        self.assertNotIn("serial_number", registry.return_value.async_get_or_create.call_args.kwargs)
        self.assertEqual(trouble.extra_state_attributes["powerg_id"], "101-0042")
        self.assertEqual(trouble.extra_state_attributes["powerg_label_code"], "0614802A")

    @patch.object(binary_sensor.dr, "async_get")
    async def test_powerg_id_sensor_tracks_enrollment(self, registry):
        from custom_components.neohub import sensor
        from homeassistant.const import EntityCategory

        registry.return_value.async_get_or_create.return_value.id = "panel"
        client = self.hub.client
        client._connected = True
        added = []
        await sensor.async_setup_entry(self.hass, self.entry, added.extend)

        def update(*items):
            client._handle_message(dict(type="devices_update", session_id="BENCH", devices=list(items)))

        device = dict(device_id="PowerG-A", bus="PowerG", device_type="Wireless zone")
        update(device)
        self.assertFalse(added)
        update(dict(device, powerg_id="101-0042"))
        entity, = added
        self.assertEqual(entity.entity_category, EntityCategory.DIAGNOSTIC)
        self.assertEqual(entity.device_info.identifiers, self.zones[3].device_info.identifiers)
        self.assertEqual(entity.native_value, "101-0042")
        update()
        self.assertFalse(entity.available)
        update(dict(device, slot=4, powerg_id="101-0042"))
        self.assertTrue(entity.available)
        self.assertEqual(len(added), 1)
        client._connected = False
        self.assertFalse(entity.available)

    async def test_key_activity_is_live_only_and_alarm_source_survives_restore(self):
        from custom_components.neohub.panel_diagnostics import PanelSensor

        self.hass.bus = Mock()
        self.hub.async_setup()
        state = snapshot()
        alarm = {"alarm_source": "Alarm Zone 10", "zone_number": 10, "partition": 1}
        state["sessions"][0]["diagnostics"] = {"last_alarm": alarm}
        with patch.object(coordinator, "async_dispatcher_send"):
            self.hub.client._handle_message(state)
        self.hass.bus.async_fire.assert_not_called()
        last = PanelSensor(self.hub, "BENCH", "last_alarm", "Last alarm source")
        self.assertIn("Contact 10", last.native_value)
        for action in ("panic", "panic_restore"):
            self.hub.client._handle_message({
                "type": "panel_activity", "session_id": "BENCH",
                "activity": {"partition": 1, "wireless_key_action": action,
                             "alarm_source": "Wireless panic" if action == "panic" else None},
            })
        self.assertEqual(last.native_value, "Wireless panic")
        self.assertEqual(self.hass.bus.async_fire.call_count, 2)
        self.assertEqual(self.hass.bus.async_fire.call_args.args[0], "neohub_wireless_key")
        await self.hub.async_shutdown()

    async def test_partial_health_and_partition_alarm_sources(self):
        from custom_components.neohub.panel_diagnostics import PanelFlag, PanelSensor

        session = self.hub.state["BENCH"]
        data = session["diagnostics"] = {"health_complete": False, "active_troubles": [
            {"device_class": 1, "code": 3}, {"device_class": 0, "code": 132}]}
        battery = PanelFlag(self.hub, "BENCH", "battery", "Panel battery")
        self.assertIsNone(battery.is_on)
        self.assertTrue(PanelFlag(self.hub, "BENCH", "ac", "AC").is_on)
        data["health_complete"] = True
        self.assertFalse(battery.is_on)
        session["zones"][1].update(in_alarm=True)
        session["zones"][2].update(in_alarm=True, partitions=[2])
        self.assertEqual(self.panel.extra_state_attributes["alarm_sources"],
                         [{"zone_number": 10, "name": "Contact 10"}])
        self.assertEqual(PanelSensor(self.hub, "BENCH", "alarm_zones", "Zones").native_value, "10, 11")
        session["zones"][1].update(in_alarm=False, alarm_memory=True)
        self.assertNotIn("alarm_sources", self.panel.extra_state_attributes)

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

    async def test_verified_removal_and_rediscovery(self):
        from custom_components.neohub import switch, zones

        switches = []
        await switch.async_setup_entry(self.hass, self.entry, switches.extend)
        state = snapshot()
        current = state["sessions"][0]
        current["zones"] = current["zones"][:1]
        registry = Mock()
        registry.async_get_entity_id.side_effect = lambda domain, platform, uid: domain + "." + uid
        registry.async_get.side_effect = lambda key: SimpleNamespace(
            config_entry_id="other" if "11" in key else self.entry.entry_id)
        with patch.object(zones.er, "async_get", return_value=registry):
            self.hub.client._handle_full_state(state)
            registry.async_remove.assert_not_called()
            current["unused_zones"] = [10, 11]
            self.hub.client._handle_full_state(state)
            registry.async_remove.assert_has_calls([
                call("binary_sensor.BENCH_zone_10"), call("switch.BENCH_zone_10_bypass")
            ], any_order=True)
            self.assertEqual(registry.async_remove.call_count, 2)
            self.hub.client._handle_full_state(snapshot())
            self.assertEqual(self.zones[-2].unique_id, "BENCH_zone_10")
            self.assertEqual(switches[-2].unique_id, "BENCH_zone_10_bypass")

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

    async def test_arm_before_exit_delay_is_not_published_as_armed(self):
        with patch.object(type(self.panel), "async_write_ha_state") as write, \
                patch("custom_components.neohub.alarm_control_panel.asyncio.get_running_loop") as loop:
            timer = loop.return_value.call_later
            self.panel._handle_update({"status": "armed_away"})
            self.panel._handle_update({"status": "armed_away"})
            timer.assert_called_once()
            write.assert_not_called()
            self.panel._handle_update({"status": "arming"})
            timer.return_value.cancel.assert_called_once()
            self.assertEqual(self.panel.alarm_state.value, "arming")
            self.panel._handle_update({"status": "armed_away"})
            self.assertEqual(self.panel.alarm_state.value, "armed_away")
            self.assertEqual(write.call_count, 2)

    async def test_arm_without_exit_delay_is_published_after_grace_period(self):
        with patch.object(type(self.panel), "async_write_ha_state") as write, \
                patch("custom_components.neohub.alarm_control_panel.asyncio.get_running_loop") as loop:
            self.panel._handle_update({"status": "armed_home"})
            delay, finish = loop.return_value.call_later.call_args.args
            self.assertEqual(delay, 0.5)
            finish()
            self.assertEqual(self.panel.alarm_state.value, "armed_home")
            write.assert_called_once()

    async def test_entry_delay_through_client_and_dispatcher(self):
        self.hub._register_callbacks()
        listeners = {}

        def connect(hass, signal, callback):
            listeners[signal] = callback
            return Mock()

        def dispatch(hass, signal, data):
            if signal in listeners:
                listeners[signal](data)

        self.panel.hass = self.hass
        with patch.object(alarm_control_panel, "async_dispatcher_connect", connect), \
                patch.object(coordinator, "async_dispatcher_send", dispatch), \
                patch.object(type(self.panel), "async_write_ha_state"):
            await self.panel.async_added_to_hass()
            client = self.hub.client
            for status in ("arming", "armed_away", "pending", "triggered", "disarmed"):
                client._handle_message(dict(type="partition_update", session_id="BENCH",
                                            partition_number=1, status=status))
                self.assertEqual(self.hub.state["BENCH"]["partitions"][0]["status"], status)
                self.assertEqual(self.panel.alarm_state.value, status)

            # A reconnect while the entry timer is running must restore Pending too.
            state = snapshot()
            state["sessions"][0]["partitions"][0]["status"] = "pending"
            client._handle_message(state)
            self.assertEqual(self.panel.alarm_state.value, "pending")

    async def test_partition_states_and_unknown_fallback(self):
        with patch.object(type(self.panel), "async_write_ha_state"):
            for status in ("arming", "armed_away", "armed_home", "armed_night", "pending", "triggered", "disarmed"):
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
            self.entry, [Platform.ALARM_CONTROL_PANEL, Platform.BINARY_SENSOR, Platform.EVENT, Platform.SENSOR, Platform.SWITCH])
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
