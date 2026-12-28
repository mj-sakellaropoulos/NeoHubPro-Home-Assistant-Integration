"""Zone bypass and virtual contact switches."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo

from .actions import run_action
from .zones import track_zones
from .pyneohub.client import VIRTUAL_FLAGS
from .const import DOMAIN, SIGNAL_CONNECTION_STATE, SIGNAL_STATE_UPDATED


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    track_zones(hass, entry, hub, async_add_entities, "switch",
                lambda session_id, session, zone: ZoneBypass(hub, session_id, zone))

    # Mappings may arrive after startup via [560] reads or panel notifications.
    known = set()

    @callback
    def discover():
        new = []
        for session_id, session in hub.state.items():
            for channel in session.get("pgms", []):
                identity = (session_id, "pgm", channel["partition_number"], channel["output"], tuple(channel["slots"]))
                if identity not in known:
                    known.add(identity)
                    new.append(PgmSwitch(hub.client, session_id, channel))
            for zone in session.get("virtual_zones", []):
                identity = (session_id, zone["slot"], zone["zone_number"])
                if identity not in known:
                    known.add(identity)
                    new.append(VirtualContact(hub.client, session_id, zone))
        if new:
            async_add_entities(new)

    entry.async_on_unload(hub.client.register_virtual_zones_callback(discover))
    entry.async_on_unload(hub.client.register_pgms_callback(discover))
    discover()


class VirtualContact(SwitchEntity):
    """A slot and zone pair. A reassignment must never redirect an automation."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:electric-switch"

    def __init__(self, client, session_id, zone):
        self._client = client
        self._session = session_id
        self._slot = zone["slot"]
        self._number = zone["zone_number"]
        self._attr_unique_id = f"{session_id}_virtual_{self._slot}_zone_{self._number}"
        self._attr_name = f"Virtual {self._slot} · {zone['name']} open"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, session_id)})

    @property
    def _zone(self):
        zones = self._client.state.get(self._session, {}).get("virtual_zones", [])
        return next((z for z in zones if z["slot"] == self._slot and z["zone_number"] == self._number), None)

    @property
    def available(self):
        return (self._client.connected and self._zone is not None and
                {"set_virtual_zone", "command_result"} <= self._client.capabilities)

    @property
    def is_on(self):
        report = (self._zone or {}).get("reported")
        return None if report is None else bool(report & VIRTUAL_FLAGS["open"])

    @property
    def extra_state_attributes(self):
        zone = self._zone or {}
        attrs = {"slot": self._slot, "zone_number": self._number}
        for key, bit in VIRTUAL_FLAGS.items():
            reported = bit <= 8
            value = zone.get("reported" if reported else "last_sent")
            attrs[key if reported else f"last_sent_{key}"] = None if value is None else bool(value & bit)
        return attrs

    async def async_added_to_hass(self):
        self.async_on_remove(self._client.register_virtual_zones_callback(self.async_write_ha_state))

    async def async_set_virtual_zone(self, **flags):
        if not self.available:
            raise HomeAssistantError("Virtual zone unavailable or reassigned")
        await run_action(self._client.set_virtual_zone(self._session, self._slot, self._number, **flags))

    async def async_turn_on(self, **kwargs):
        await self.async_set_virtual_zone(open=True)

    async def async_turn_off(self, **kwargs):
        await self.async_set_virtual_zone(open=False)


class ZoneBypass(SwitchEntity):
    async def async_set_virtual_zone(self, **flags):
        raise HomeAssistantError("Select a virtual contact switch, not a bypass switch")

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:shield-off-outline"

    def __init__(self, hub, session_id, zone):
        self._hub = hub
        self._session_id = session_id
        self._number = zone["zone_number"]
        self._partition = zone["partitions"][0]
        self._attr_unique_id = f"{session_id}_zone_{self._number}_bypass"
        self._attr_name = f"Bypass {zone.get('name') or 'Zone ' + str(self._number)}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, session_id)})

    @callback
    def update_assignment(self, partition):
        if self._partition != partition:
            self._partition = partition
            if self.hass is not None:
                self.async_write_ha_state()

    @property
    def _zone(self):
        zones = self._hub.state.get(self._session_id, {}).get("zones", [])
        return next((z for z in zones if z["zone_number"] == self._number), None)

    @property
    def available(self):
        zone = self._zone
        return (self._hub.connected and {"command_result", "bypass_zone"} <= self._hub.client.capabilities
                and zone is not None and zone.get("partitions") == [self._partition])

    @property
    def is_on(self):
        return (self._zone or {}).get("bypassed")

    async def async_added_to_hass(self):
        for signal in (SIGNAL_CONNECTION_STATE,
                       f"{SIGNAL_STATE_UPDATED}_zone_{self._session_id}_{self._number}"):
            self.async_on_remove(async_dispatcher_connect(self.hass, signal, self._updated))

    @callback
    def _updated(self, _data):
        self.async_write_ha_state()

    async def _set(self, bypass):
        if not self.available:
            raise HomeAssistantError("Zone unavailable or partition assignment changed")
        await run_action(self._hub.client.bypass_zone(
            self._session_id, self._partition, self._number, bypass))

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)



class PgmSwitch(SwitchEntity):
    """A partition command output can operate several physical PGMs."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:electric-switch"

    def __init__(self, client, session, channel):
        self._client = client
        self._session = session
        self._partition = channel["partition_number"]
        self._output = channel["output"]
        self._slots = channel["slots"]
        label = ", ".join(map(str, self._slots))
        key = "_".join(map(str, self._slots))
        self._attr_unique_id = f"{session}_pgm_{self._partition}_{self._output}_{key}"
        self._attr_name = f"PGM {label} · Partition {self._partition} output {self._output}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, session)})
        self._attr_extra_state_attributes = {"pgm_slots": self._slots, "partition": self._partition,
                                             "command_output": self._output}

    @property
    def _channel(self):
        channels = self._client.state.get(self._session, {}).get("pgms", [])
        return next((c for c in channels if c["partition_number"] == self._partition
                     and c["output"] == self._output and c["slots"] == self._slots), None)

    @property
    def available(self):
        return (self._client.connected and self._channel is not None
                and {"set_pgm", "command_result"} <= self._client.capabilities)

    @property
    def is_on(self):
        return (self._channel or {}).get("active")

    async def async_added_to_hass(self):
        self.async_on_remove(self._client.register_pgms_callback(self.async_write_ha_state))

    async def _set(self, on):
        if not self.available:
            raise HomeAssistantError("PGM unavailable or reassigned")
        await run_action(self._client.set_pgm(self._session, self._partition, self._output, self._slots, on))

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
