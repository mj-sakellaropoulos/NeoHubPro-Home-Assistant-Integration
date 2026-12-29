"""Binary sensor platform for DSC Neo integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .panel_diagnostics import discover as discover_panel_diagnostics
from .const import DOMAIN, SIGNAL_CONNECTION_STATE, SIGNAL_STATE_UPDATED
from .coordinator import NeoHubCoordinator
from .zones import track_zones

_LOGGER = logging.getLogger(__name__)

DEVICE_CLASS_MAP: dict[str, BinarySensorDeviceClass] = {
    "door": BinarySensorDeviceClass.DOOR,
    "window": BinarySensorDeviceClass.WINDOW,
    "motion": BinarySensorDeviceClass.MOTION,
    "smoke": BinarySensorDeviceClass.SMOKE,
    "gas": BinarySensorDeviceClass.GAS,
    "moisture": BinarySensorDeviceClass.MOISTURE,
    "vibration": BinarySensorDeviceClass.VIBRATION,
    "safety": BinarySensorDeviceClass.SAFETY,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DSC Neo binary sensor entities."""
    coordinator: NeoHubCoordinator = hass.data[DOMAIN][entry.entry_id]

    discover_panel_diagnostics(coordinator, entry, async_add_entities, binary=True)

    def make_zone(session_id, session, zone):
        return DscZoneSensor(
            coordinator=coordinator,
            session_id=session_id,
            session_name=session.get("name", f"NeoHubPro {session_id}"),
            zone_number=zone["zone_number"],
            zone_name=zone.get("name", f"Zone {zone['zone_number']}"),
            device_class_str=zone.get("device_class", ""),
            initial_open=zone.get("open", False),
            initial_bypassed=zone.get("bypassed", False),
            partition_list=zone.get("partitions", []),
            in_alarm=zone.get("in_alarm"),
            alarm_memory=zone.get("alarm_memory"),
        )

    track_zones(hass, entry, coordinator, async_add_entities, "binary_sensor", make_zone)

    # Enrollment can finish after platform setup. Share one index across all sensors.
    enrolled = {}
    known = {}
    topology = {}
    topology_ids = {}

    @callback
    def refresh_devices():
        enrolled.clear()
        new = []
        for session_id, session in coordinator.state.items():
            devices = [d for d in session.get("devices", []) if isinstance(d, dict) and d.get("device_id")]
            if not devices:
                continue
            registry = dr.async_get(hass)
            panel = registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, session_id)},
                name=session.get("name") or session_id,
                manufacturer="DSC",
                model="Neo",
            )
            hosts = {}
            # Register the physical host first, regardless of wire order.
            for device in sorted(devices, key=lambda d: d["bus"] == "PowerG"):
                device_id = device["device_id"]
                key = (session_id, device_id)
                enrolled[key] = device
                parent_id = panel.id
                if device["bus"] == "PowerG":
                    parent_id = hosts.get(device.get("parent_device_id"), panel.id)
                info = device_metadata(session_id, device, parent_id)
                if topology.get(key) != info:
                    registered = registry.async_get_or_create(
                        config_entry_id=entry.entry_id,
                        identifiers=info.identifiers,
                        via_device_id=info.via_device_id,
                        name=info.name,
                        manufacturer=info.manufacturer,
                        model=info.model,
                    )
                    topology[key] = info
                    for sensor in known.get(key, []):
                        sensor.update_device_info(info)
                    topology_ids[key] = registered.id
                if device.get("is_powerg_host") and device["bus"] == "Corbus":
                    hosts[device_id] = topology_ids[key]
                if key in known:
                    continue
                known[key] = []
                for field, name, kind in DEVICE_FLAGS:
                    if field == "low_battery" and device["bus"] == "Corbus" and "supply" not in device["device_type"].lower():
                        continue
                    sensor = DeviceDiagnostic(coordinator.client, enrolled, key, field, name, kind, parent_id)
                    known[key].append(sensor)
                    new.append(sensor)
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.client.register_devices_callback(refresh_devices))
    refresh_devices()


class DscZoneSensor(BinarySensorEntity):
    """Representation of a DSC Neo zone as a binary sensor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: NeoHubCoordinator,
        session_id: str,
        session_name: str,
        zone_number: int,
        zone_name: str,
        device_class_str: str,
        initial_open: bool,
        initial_bypassed: bool,
        partition_list: list[int],
        in_alarm: bool | None = None,
        alarm_memory: bool | None = None,
    ) -> None:
        """Initialize the binary sensor entity."""
        self._coordinator = coordinator
        self._session_id = session_id
        self._zone_number = zone_number
        self._bypassed = initial_bypassed
        self._alarms = {k: v for k, v in (("in_alarm", in_alarm), ("alarm_memory", alarm_memory)) if v is not None}
        self._partition_list = partition_list
        self._attr_unique_id = f"{session_id}_zone_{zone_number}"
        self._attr_name = zone_name
        self._attr_is_on = initial_open
        self._attr_device_class = DEVICE_CLASS_MAP.get(device_class_str)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, session_id)},
            name=session_name,
            manufacturer="DSC",
            model="Neo",
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra state attributes."""
        return {
            **self._alarms,
            "bypassed": self._bypassed,
            "partitions": self._partition_list,
        }

    @property
    def available(self) -> bool:
        """Return True if the entity is available."""
        return self._coordinator.connected

    async def async_added_to_hass(self) -> None:
        """Register dispatch listeners when added to hass."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                f"{SIGNAL_STATE_UPDATED}_zone_{self._session_id}_{self._zone_number}",
                self._handle_update,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_CONNECTION_STATE,
                self._handle_connection_state,
            )
        )

    @callback
    def _handle_update(self, data: dict[str, Any]) -> None:
        """Handle a zone state update."""
        for key in ("in_alarm", "alarm_memory"):
            if key in data:
                self._alarms[key] = data[key]
        if "open" in data:
            self._attr_is_on = data["open"]
        if "bypassed" in data:
            self._bypassed = data["bypassed"]
        if "partitions" in data:
            self._partition_list = data["partitions"]
        self.async_write_ha_state()

    @callback
    def _handle_connection_state(self, connected: bool) -> None:
        """Handle a connection state change."""
        self.async_write_ha_state()


DEVICE_FLAGS = (
    ("trouble", "Trouble", BinarySensorDeviceClass.PROBLEM),
    ("tamper", "Tamper", BinarySensorDeviceClass.TAMPER),
    ("supervision_loss", "Supervision loss", BinarySensorDeviceClass.PROBLEM),
    ("low_battery", "Low battery", BinarySensorDeviceClass.BATTERY),
)


def device_metadata(session_id, device, parent_id):
    device_id = device["device_id"]
    model = device.get("device_model") or device["device_type"]
    if device.get("integrated_host_address") is not None:
        model += " with integrated PowerG host"
    return DeviceInfo(
        identifiers={(DOMAIN, f"{session_id}_device_{device_id}")},
        via_device_id=parent_id,
        name=device.get("zone_name") or f"{device['bus']} {device['device_type']} {device_id[-6:]}",
        manufacturer="DSC",
        model=model,
    )


class DeviceDiagnostic(BinarySensorEntity):
    """A panel-reported condition on a specific enrollment."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, client, enrolled, key, field, name, kind, parent_id):
        self._client = client
        self._enrolled = enrolled
        self._key = key
        self._field = field
        session_id, device_id = key
        device = enrolled[key]
        identity = f"{session_id}_device_{device_id}"
        self._attr_unique_id = f"{identity}_{field}"
        self._attr_name = name
        self._attr_device_class = kind
        self.update_device_info(device_metadata(session_id, device, parent_id))

    def update_device_info(self, info):
        self._attr_device_info = info

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self._client.register_devices_callback(self.async_write_ha_state))

    @property
    def available(self):
        return self._client.connected and self._key in self._enrolled

    @property
    def is_on(self):
        return self._enrolled.get(self._key, {}).get(self._field)

    @property
    def extra_state_attributes(self):
        if self._field != "trouble":
            return {}
        device = self._enrolled.get(self._key, {})
        return {key: device[key] for key in (
            "bus", "slot", "section", "address", "parent_device_id", "is_powerg_host",
            "powerg_id", "powerg_label_code", "device_model",
            "integrated_host_address", "zone_number", "zone_name", "inventory_at", "summary_at", "complete", "active_troubles"
        ) if device.get(key) is not None}
