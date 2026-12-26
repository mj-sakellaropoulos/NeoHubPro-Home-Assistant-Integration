"""Action and switch contracts, isolated from real panels."""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import yaml
from homeassistant.core import HomeAssistant
import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError

from custom_components import neohub
from custom_components.neohub import actions, alarm_control_panel, switch
from custom_components.neohub.coordinator import NeoHubCoordinator
from custom_components.neohub.pyneohub import NeoHubConnectionError, NeoHubError


class ActionTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = SimpleNamespace(data={})
        self.entry = SimpleNamespace(entry_id="test", async_on_unload=self.addCleanup)
        self.hub = NeoHubCoordinator(self.hass, "example.invalid", 8080, False)
        self.hass.data["neohub"] = {"test": self.hub}
        self.client = self.hub.client
        self.client._connected = True
        self.client._ws = SimpleNamespace(closed=False, send_json=AsyncMock(), close=AsyncMock())
        self.addAsyncCleanup(self.client.disconnect)
        self.client._handle_message({
            "type": "full_state",
            "capabilities": ["bypass_zone", "send_banner", "buzzer", "command_result"],
            "sessions": [{"session_id": "A", "partitions": [{"partition_number": 2}],
                          "zones": [{"zone_number": 10, "partitions": [2], "bypassed": False},
                                    {"zone_number": 11, "partitions": [1, 2]},
                                    {"zone_number": 12, "partitions": []}]}],
        })
        panels, switches = [], []
        await alarm_control_panel.async_setup_entry(self.hass, self.entry, panels.extend)
        await switch.async_setup_entry(self.hass, self.entry, switches.extend)
        self.panel, = panels
        self.switch, = switches
        self.switches = switches
        self.sent = asyncio.Queue()
        self.client._ws.send_json.side_effect = self.sent.put_nowait

    async def start(self, command):
        task = asyncio.create_task(command)
        self.addCleanup(task.cancel)
        frame = await asyncio.wait_for(self.sent.get(), 2)
        self.assertEqual(frame["session_id"], "A")
        self.assertEqual(frame["partition_number"], 2)
        self.assertFalse(task.done())
        return task, frame

    def reply(self, frame, success=True):
        self.client._handle_message({"type": "command_result", "request_id": frame["request_id"],
                                     "success": success, "message": None if success else "Panel busy"})

    async def test_registration_and_ui_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            hass = HomeAssistant(directory)
            self.assertTrue(await neohub.async_setup(hass, {}))
            descriptions = yaml.safe_load(Path(neohub.__file__).with_name("services.yaml").read_text())
            self.assertEqual(set(descriptions), {"bypass_zone", "send_banner", "buzzer", "set_virtual_zone"})
            for name, description in descriptions.items():
                self.assertTrue(hass.services.has_service("neohub", name))
                virtual = name == "set_virtual_zone"
                self.assertEqual(description["target"]["entity"]["domain"], "switch" if virtual else "alarm_control_panel")
                self.assertEqual(set(description["fields"]), set(actions.SCHEMAS[name]))
                self.assertTrue(callable(getattr(switch.VirtualContact if virtual else self.panel, "async_" + name)))
            await hass.async_stop(force=True)

    async def test_switch_follows_panel_only_and_does_not_target_shared_zones(self):
        self.assertEqual(self.switch.unique_id, "A_zone_10_bypass")
        self.assertTrue(self.switch.available)
        for value in (True, False):
            action = self.switch.async_turn_on if value else self.switch.async_turn_off
            task, frame = await self.start(action())
            self.assertEqual(frame["type"], "bypass_zone")
            self.assertEqual(frame["zone_number"], 10)
            self.assertIs(frame["bypass"], value)
            self.assertIsNone(frame["code"])
            self.reply(frame)
            await task
            self.assertIs(self.switch.is_on, not value)
            self.client._handle_message({"type": "zone_update", "session_id": "A",
                                         "zone_number": 10, "bypassed": value})
            self.assertIs(self.switch.is_on, value)
        self.client._handle_message({"type": "zone_update", "session_id": "A",
                                     "zone_number": 10, "partitions": [1]})
        self.assertFalse(self.switch.available)
        with self.assertRaises(HomeAssistantError):
            await self.switch.async_turn_on()
        self.assertTrue(self.sent.empty())

    async def test_shared_zone_explicit_partition_and_rejection(self):
        task, frame = await self.start(self.panel.async_bypass_zone(zone_number=11, bypass=True, code="0123"))
        self.assertEqual(frame["code"], "0123")
        self.assertEqual(frame["zone_number"], 11)
        self.reply(frame, False)
        with self.assertRaisesRegex(HomeAssistantError, "Panel busy"):
            await task
        with self.assertRaisesRegex(HomeAssistantError, "not assigned"):
            await self.panel.async_bypass_zone(zone_number=12, bypass=True)
        self.assertTrue(self.sent.empty())

    async def test_banner_buzzer_results_can_arrive_out_of_order(self):
        banner, first = await self.start(self.panel.async_send_banner(
            line1="Café", line2="Open", route="partition", duration=10))
        tone, second = await self.start(self.panel.async_buzzer(pattern=11, keypad=2, duration=3))
        self.assertEqual((first["type"], first["route"], first["line1"], first["line2"], first["duration"]),
                         ("send_banner", "partition", "Café", "Open", 10))
        self.assertEqual((second["type"], second["pattern"], second["keypad"], second["duration"]),
                         ("buzzer", 11, 2, 3))
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.reply(second)
        await tone
        self.assertFalse(banner.done())
        self.reply(first, False)
        with self.assertRaisesRegex(HomeAssistantError, "Panel busy"):
            await banner
        self.assertFalse(self.client._pending)

    async def test_stop_pattern_forces_zero_duration(self):
        task, frame = await self.start(self.panel.async_buzzer(pattern=0))
        self.assertEqual((frame["pattern"], frame["duration"]), (0, 0))
        self.reply(frame)
        await task

    async def test_disconnect_fails_pending_commands_without_replay(self):
        task, frame = await self.start(self.client.send_banner("A", 2, line1="Test"))
        await self.client.disconnect()
        with self.assertRaises(NeoHubConnectionError):
            await task
        self.reply(frame)
        self.assertFalse(self.client._pending)
        self.assertFalse(self.switch.available)
        with self.assertRaises(HomeAssistantError):
            await self.panel.async_buzzer(pattern=9)
        self.assertTrue(self.sent.empty())

    async def test_timeout_and_late_acknowledgement(self):
        timeout = asyncio.timeout
        with patch.object(asyncio, "timeout", side_effect=lambda _: timeout(0)):
            with self.assertRaisesRegex(NeoHubError, "timed out"):
                await self.client.buzzer("A", 2)
        self.reply(self.sent.get_nowait())
        self.assertFalse(self.client._pending)

    async def test_old_server_never_receives_unacknowledged_writes(self):
        self.client._handle_message({"type": "full_state", "sessions": list(self.client.state.values())})
        self.assertFalse(self.switch.available)
        with self.assertRaisesRegex(HomeAssistantError, "restart NeoHub"):
            await self.panel.async_send_banner(line1="Test")
        self.assertTrue(self.sent.empty())

    async def test_blank_banner_never_sent(self):
        with self.assertRaisesRegex(HomeAssistantError, "at least one"):
            await self.panel.async_send_banner(line1=" ")
        self.assertTrue(self.sent.empty())

    async def test_action_schemas_and_selector_defaults(self):
        banner = vol.Schema(actions.SCHEMAS["send_banner"])
        self.assertEqual(banner({"line2": "Café"}), {
            "keypad": 1, "line1": "", "line2": "Café", "route": "both", "duration": 5})
        tone = vol.Schema(actions.SCHEMAS["buzzer"])
        self.assertEqual(tone({"pattern": "11"}), {"keypad": 1, "duration": 1, "pattern": 11})
        bypass = vol.Schema(actions.SCHEMAS["bypass_zone"])
        for schema, data in [(tone, {"pattern": 37}), (tone, {"pattern": 1.5}), (tone, {"pattern": True}), (tone, {"pattern": 9, "duration": 0}),
                             (banner, {"line1": "a" * 17}), (banner, {"line2": "\n"}),
                             (banner, {"route": "all"}), (banner, {"keypad": 33}),
                             (bypass, {"zone_number": 0, "bypass": True}),
                             (bypass, {"zone_number": 10}), (bypass, {"zone_number": 10, "bypass": "no"})]:
            with self.subTest(data=data), self.assertRaises(vol.Invalid):
                schema(data)

    def map_contact(self, zone=10, report=2, sent=None):
        self.client.capabilities.add("set_virtual_zone")
        self.client._handle_message({
            "type": "virtual_zones_update", "session_id": "A",
            "virtual_zones": [{"slot": 1, "zone_number": zone, "name": "Contact",
                               "reported": report, "last_sent": sent}] if zone else [],
        })

    async def test_virtual_contact_discovery_remap_and_unmap(self):
        self.map_contact()
        old = self.switches[-1]
        self.assertEqual(old.unique_id, "A_virtual_1_zone_10")
        self.map_contact()
        self.assertEqual(len(self.switches), 2)
        self.map_contact(11)
        self.assertFalse(old.available)
        self.assertTrue(self.switches[-1].available)
        with self.assertRaises(HomeAssistantError):
            await old.async_turn_on()
        self.map_contact(0)
        self.assertFalse(self.switches[-1].available)
        self.assertTrue(self.sent.empty())

    async def test_virtual_switch_uses_reported_state_and_preserves_other_flags(self):
        self.map_contact(report=2)
        contact = self.switches[-1]
        self.assertTrue(contact.extra_state_attributes["tamper"])
        self.assertIsNone(contact.extra_state_attributes["last_sent_masked"])
        task = asyncio.create_task(contact.async_turn_on())
        self.addCleanup(task.cancel)
        frame = await asyncio.wait_for(self.sent.get(), 2)
        self.assertNotIn("partition_number", frame)
        self.assertEqual((frame["type"], frame["session_id"], frame["slot"], frame["zone_number"],
                          frame["mask"], frame["values"]), ("set_virtual_zone", "A", 1, 10, 1, 1))
        self.reply(frame)
        await task
        self.assertFalse(contact.is_on)
        self.map_contact(report=3, sent=35)
        self.assertTrue(contact.is_on)
        self.assertTrue(contact.extra_state_attributes["last_sent_masked"])

    async def test_virtual_multi_flag_rejection_and_empty_patch(self):
        self.map_contact(report=None)
        contact = self.switches[-1]
        self.assertIsNone(contact.is_on)
        with self.assertRaises(HomeAssistantError):
            await contact.async_set_virtual_zone()
        task = asyncio.create_task(contact.async_set_virtual_zone(fault=False, masked=True, low_battery=True))
        self.addCleanup(task.cancel)
        frame = await asyncio.wait_for(self.sent.get(), 2)
        self.assertEqual((frame["mask"], frame["values"]), (44, 40))
        self.reply(frame, False)
        with self.assertRaisesRegex(HomeAssistantError, "Panel busy"):
            await task
        self.assertIsNone(contact.is_on)
