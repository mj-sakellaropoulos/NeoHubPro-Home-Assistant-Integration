"""Live panel events. Downloaded history is never replayed."""

from homeassistant.components.event import EventEntity
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo

from .const import DOMAIN, WIRELESS_KEY_ACTIONS


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    seen = set()

    @callback
    def discover():
        new = []
        for sid, session in hub.state.items():
            if sid not in seen and isinstance(session.get("diagnostics"), dict):
                seen.add(sid)
                new.extend((WirelessKeyEvent(hub, sid), BufferEvent(hub, sid), ArmDisarmEvent(hub, sid)))
        if new:
            async_add_entities(new)

    entry.async_on_unload(hub.client.register_devices_callback(discover))
    discover()


class PanelEvent(EventEntity):
    """Receive activities only for the configured panel."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub, sid):
        super().__init__()
        self.hub = hub
        self.sid = sid
        self._attr_unique_id = f"{sid}_{self.kind}_event"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, sid)})

    @property
    def available(self):
        return self.hub.connected and bool(self.hub.state.get(self.sid, {}).get("diagnostics"))

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        client = self.hub.client
        self.async_on_remove(client.register_activity_callback(self._activity))
        self.async_on_remove(client.register_devices_callback(self.async_write_ha_state))


class WirelessKeyEvent(PanelEvent):
    """The event code identifies an action and partition, not a specific key."""

    kind = "wireless_key"
    _attr_event_types = list(WIRELESS_KEY_ACTIONS)
    _attr_name = "Wireless key"
    _attr_icon = "mdi:remote"

    @callback
    def _activity(self, sid, data):
        action = data.get("wireless_key_action")
        if sid == self.sid and action in WIRELESS_KEY_ACTIONS:
            self._trigger_event(action, {k: data.get(k) for k in ("partition", "code", "received_at")})
            self.async_write_ha_state()


class BufferEvent(PanelEvent):
    """One occurrence per live 0x0110 notification."""

    kind = "event_buffer"
    _attr_name = "Event buffer"
    _attr_icon = "mdi:format-list-bulleted"
    _attr_event_types = ["record"]

    @callback
    def _activity(self, sid, data):
        record = data.get(self.kind)
        if sid == self.sid and isinstance(record, dict):
            self._trigger_event("record", dict(record))
            self.async_write_ha_state()


class ArmDisarmEvent(PanelEvent):
    """Consolidated live opening and closing details."""

    kind = "arm_disarm"
    _attr_name = "Arm disarm"
    _attr_icon = "mdi:shield-key"
    _attr_event_types = ["arm", "disarm"]

    @callback
    def _activity(self, sid, data):
        record = data.get(self.kind)
        if sid == self.sid and isinstance(record, dict) and record.get("action") in self._attr_event_types:
            self._trigger_event(record["action"], dict(record))
            self.async_write_ha_state()
