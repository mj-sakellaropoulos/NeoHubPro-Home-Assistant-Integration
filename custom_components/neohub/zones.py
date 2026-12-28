"""Discover live zones and retire only slots explicitly reported as unused."""

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


def track_zones(hass, entry, hub, add_entities, platform, factory):
    """Limit registry changes to this NeoHub entry, session and zone platform."""
    known = {}
    bypass = platform == "switch"

    @callback
    def refresh(_message=None):
        additions = []
        for session_id, session in hub.state.items():
            zones = {z["zone_number"]: z for z in session.get("zones", [])}
            unused = session.get("unused_zones")
            if (isinstance(unused, list) and unused
                    and all(type(n) is int and 1 <= n <= 255 for n in unused)
                    and not zones.keys() & set(unused)):
                registry = er.async_get(hass)
                for number in unused:
                    uid = f"{session_id}_zone_{number}" + ("_bypass" if bypass else "")
                    entity_id = registry.async_get_entity_id(platform, DOMAIN, uid)
                    row = registry.async_get(entity_id) if entity_id else None
                    if row and row.config_entry_id == entry.entry_id:
                        registry.async_remove(entity_id)
                    known.pop((session_id, number), None)

            for number, zone in zones.items():
                key = (session_id, number)
                partitions = zone.get("partitions", [])
                if bypass and len(partitions) != 1:
                    continue
                if key in known:
                    if bypass:
                        known[key].update_assignment(partitions[0])
                    continue
                entity = factory(session_id, session, zone)
                known[key] = entity
                additions.append(entity)
        if additions:
            add_entities(additions)

    entry.async_on_unload(hub.client.register_full_state_callback(refresh))
    refresh()
