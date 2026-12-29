"""Panel-level diagnostics from existing session and trouble reports."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.util.dt import parse_datetime

from .const import DOMAIN

# Each tuple identifies a set of device classes and a set of trouble codes.
# None means all classes. Never infer panel battery condition from a zone battery.
TROUBLES = {
    "ac": ("AC trouble", (0,), (9, 132)),
    "battery": ("Panel battery trouble", (0,), (3, 134, 135, 150, 156, 157)),
    "charger": ("Charger fault", (0,), (136,)),
    "bell": ("Bell trouble", None, (48,)),
    "communication": ("Communication trouble", None, (5, 34, 153)),
    "cellular": ("Cellular trouble", None, (80, 85, 149, 152)),
    "ethernet": ("Ethernet trouble", None, (96,)),
    "telephone": ("Telephone line trouble", None, (59,)),
    "service": ("Service required", None, (33,)),
    "clock": ("Clock trouble", None, (63,)),
    "rf": ("RF interference", None, (53,)),
    "bus": ("Bus trouble", None, (138, 139)),
    "tamper": ("Any tamper", None, (1, 129)),
    "supervision": ("Any supervision loss", None, (128,)),
    "fire": ("Fire trouble", None, (55,)),
    "co": ("CO trouble", None, (56,)),
    "ground": ("Ground fault", None, (57,)),
    "auxiliary": ("Auxiliary power trouble", None, (140, 158)),
}
FLAGS = {
    "connected": "Panel connected",
    "initialized": "Panel initialized",
    "health_incomplete": "Health scan incomplete",
    "inventory_incomplete": "Inventory incomplete",
    "any": "Any trouble",
    **{key: spec[0] for key, spec in TROUBLES.items()},
}
TIMES = {"connected_at": "Connected since", "inventory_at": "Last inventory",
         "health_at": "Last trouble summary"}
SENSORS = {
    **TIMES, "device_count": "Enrolled devices", "zone_count": "Tracked zones",
    "trouble_count": "Active trouble count", "last_alarm": "Last alarm source",
    "alarm_zones": "Active alarm zones",
}


def discover(hub, entry, add, binary):
    """Discover once per session, including sessions connected after HA startup."""
    seen = set()

    @callback
    def refresh():
        new = []
        for sid, session in hub.state.items():
            if sid in seen or not isinstance(session.get("diagnostics"), dict):
                continue
            seen.add(sid)
            entity, fields = (PanelFlag, FLAGS) if binary else (PanelSensor, SENSORS)
            new.extend(entity(hub, sid, key, name) for key, name in fields.items())
        if new:
            add(new)

    entry.async_on_unload(hub.client.register_devices_callback(refresh))
    refresh()


class PanelField:
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, sid, key, name):
        super().__init__()
        self.hub, self.sid, self.key = hub, sid, key
        self._attr_name = name
        self._attr_unique_id = f"{sid}_panel_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, sid)})

    @property
    def session(self):
        return self.hub.state.get(self.sid, {})

    @property
    def data(self):
        return self.session.get("diagnostics") or {}

    @property
    def available(self):
        return self.key == "connected" or (self.hub.connected and bool(self.data))

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.hub.client.register_devices_callback(self.async_write_ha_state))
        if self.key == "alarm_zones":
            self.async_on_remove(self.hub.client.register_zone_update_callback(self._zone_changed))

    @callback
    def _zone_changed(self, data):
        if data.get("session_id") == self.sid and "in_alarm" in data:
            self.async_write_ha_state()


class PanelFlag(PanelField, BinarySensorEntity):
    def __init__(self, hub, sid, key, name):
        super().__init__(hub, sid, key, name)
        if key == "connected":
            self._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        elif key != "initialized":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM

    def _reports(self):
        reports = self.data.get("active_troubles", [])
        if self.key == "any":
            return reports
        classes, codes = TROUBLES[self.key][1:]
        return [r for r in reports if r["code"] in codes
                and (classes is None or r["device_class"] in classes)]

    @property
    def is_on(self):
        if self.key == "connected":
            return self.hub.connected and bool(self.session)
        if self.key == "initialized":
            return self.data.get("initialized")
        if self.key in ("inventory_incomplete", "health_incomplete"):
            complete = self.data.get(self.key.replace("_incomplete", "_complete"))
            return None if complete is None else not complete
        if self._reports():
            return True
        return False if self.data.get("health_complete") else None

    @property
    def extra_state_attributes(self):
        if self.key in TROUBLES or self.key == "any":
            return {"reports": self._reports()}
        return {}


class PanelSensor(PanelField, SensorEntity):
    def __init__(self, hub, sid, key, name):
        super().__init__(hub, sid, key, name)
        if key in TIMES:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        if key in ("last_alarm", "alarm_zones"):
            self._attr_entity_category = None
            self._attr_icon = "mdi:alarm-light"

    def _zones(self):
        return [z for z in self.session.get("zones", []) if z.get("in_alarm") is True]

    @property
    def native_value(self):
        value = self.data.get(self.key)
        if self.key in TIMES:
            return parse_datetime(value) if value else None
        if self.key == "zone_count":
            return len(self.session.get("zones", [])) if self.data.get("initialized") else None
        if self.key == "trouble_count":
            return len(self.data["active_troubles"]) if self.data.get("health_complete") else None
        if self.key == "alarm_zones":
            active = self._zones()
            if active:
                return ", ".join(str(z["zone_number"]) for z in active)[:255]
            zones = self.session.get("zones", [])
            return "Clear" if zones and all(z.get("in_alarm") is False for z in zones) else None
        if self.key == "last_alarm":
            if not value:
                return None
            number = value.get("zone_number")
            zone = next((z for z in self.session.get("zones", []) if z["zone_number"] == number), None)
            if zone and zone.get("name"):
                return f"Zone {number} · {zone['name']}"
            return value.get("alarm_source")
        return value

    @property
    def extra_state_attributes(self):
        if self.key == "last_alarm":
            return self.data.get("last_alarm") or {}
        if self.key == "alarm_zones":
            return {"zones": [{"number": z["zone_number"], "name": z.get("name"),
                                "partitions": z.get("partitions", [])} for z in self._zones()]}
        return {}
