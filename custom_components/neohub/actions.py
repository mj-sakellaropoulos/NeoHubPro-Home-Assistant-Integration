"""Partition-targeted Home Assistant actions for NeoHubPro."""

from collections.abc import Awaitable

import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_platform_entity_service

from .const import DOMAIN
from .pyneohub import NeoHubError
from .pyneohub.client import VIRTUAL_FLAGS


def lcd_line(value: str) -> str:
    if not isinstance(value, str) or len(value) > 16 or any(
        ord(c) > 0xFFFF or ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF
        for c in value
    ):
        raise vol.Invalid("Use at most 16 printable LCD characters per line")
    return value


def number(maximum: int, minimum: int = 1):
    def parse(value):
        if isinstance(value, bool) or not (
            isinstance(value, int) or isinstance(value, float) and value.is_integer()
            or isinstance(value, str) and value.isascii() and value.isdecimal()
        ):
            raise vol.Invalid("Expected a whole number")
        return int(value)

    return vol.All(parse, vol.Range(min=minimum, max=maximum))


SCHEMAS = {
    "set_virtual_zone": {vol.Optional(key): bool for key in VIRTUAL_FLAGS},
    "bypass_zone": {
        vol.Required("zone_number"): number(255),
        vol.Required("bypass"): bool,
        vol.Optional("code"): vol.All(str, vol.Match(r"^(?:[0-9]{4}|[0-9]{6}|[0-9]{8})$")),
    },
    "send_banner": {
        vol.Optional("line1", default=""): lcd_line,
        vol.Optional("line2", default=""): lcd_line,
        vol.Optional("keypad", default=1): number(32),
        vol.Optional("route", default="both"): vol.In(("both", "partition", "keypad")),
        vol.Optional("duration", default=5): number(255),
    },
    "buzzer": {
        vol.Required("pattern"): number(36, 0),
        vol.Optional("keypad", default=1): number(32),
        vol.Optional("duration", default=1): number(255),
    },
}


@callback
def register_actions(hass: HomeAssistant) -> None:
    for name, schema in SCHEMAS.items():
        async_register_platform_entity_service(
            hass, DOMAIN, name,
            entity_domain=Platform.SWITCH if name == "set_virtual_zone" else Platform.ALARM_CONTROL_PANEL,
            func=f"async_{name}", schema=schema,
        )


async def run_action(command: Awaitable[None]) -> None:
    try:
        await command
    except NeoHubError as exc:
        raise HomeAssistantError(str(exc)) from exc
