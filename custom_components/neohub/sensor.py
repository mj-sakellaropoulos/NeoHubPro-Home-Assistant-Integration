"""Read-only enrollment diagnostics for PowerG devices."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo

from .panel_diagnostics import discover as discover_panel_diagnostics
from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    discover_panel_diagnostics(hub, entry, async_add_entities, binary=False)
    values = {}
    known = set()

    @callback
    def refresh():
        values.clear()
        new = []
        for session_id, session in hub.state.items():
            for device in session.get("devices", []):
                if not isinstance(device, dict) or device.get("bus") != "PowerG":
                    continue
                device_id = device.get("device_id")
                powerg_id = device.get("powerg_id")
                if not device_id or not powerg_id:
                    continue
                identity = f"{session_id}_device_{device_id}"
                values[identity] = powerg_id
                if identity not in known:
                    known.add(identity)
                    new.append(PowerGIdSensor(hub.client, values, identity))
        if new:
            async_add_entities(new)

    entry.async_on_unload(hub.client.register_devices_callback(refresh))
    refresh()


class PowerGIdSensor(SensorEntity):
    """Show the enrollment ID on the existing device, independent of its slot."""

    _attr_has_entity_name = True
    _attr_name = "PowerG ID"
    _attr_icon = "mdi:identifier"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, client, values, identity):
        self._client = client
        self._values = values
        self._identity = identity
        self._attr_unique_id = f"{identity}_powerg_id"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, identity)})

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self._client.register_devices_callback(self.async_write_ha_state))

    @property
    def available(self):
        return self._client.connected and self._identity in self._values

    @property
    def native_value(self):
        return self._values.get(self._identity)
