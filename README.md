# NeoHubPro for Home Assistant

Local push integration for the NeoHubPro alarm server, forked from [NeoHub Home Assistant Integration](https://github.com/BrianHumlicek/NeoHub-Home-Assistant-Integration). The Python client ships with this integration.

**Compatibility** — Only the HS3128 has been tested with the fork. Other PowerSeries Pro models and panels supported by upstream NeoHub are likely to work. Device capabilities and available controls vary. PGM feedback and broader hardware coverage still need validation.

## Install or upgrade

1. Start NeoHubPro and allow the panel to initialize. For automatic discovery of programmed outputs and virtual zones, configure installer access on the server.
2. Copy `custom_components/neohub` to the Home Assistant configuration directory under `custom_components/neohub`. Back up the existing directory before replacing it. Restart Home Assistant.
3. Open **Settings → Devices & services** and add **NeoHubPro**. Use a server hostname reachable from Home Assistant, normally on port 8080. Existing installations can retain the same entry. The domain, service prefix and existing identifiers remain `neohub`. Install only one variant at a time.

Keep the server and panel on a trusted network. The server does not enforce bearer-token authentication. Keep access codes out of dashboard YAML.

## Changes by component

| Component | Features and fixes |
| --- | --- |
| Alarm panel and zone sensors | Subscribe to panel state changes, including active alarms. An alarm in memory alone does not mean the siren is active. |
| Switches | Bypass single-partition zones, open or restore virtual contacts and control partition command outputs. Virtual slots and PGM groups become unavailable when assignments change. Outputs sharing a command and partition operate together. |
| Actions | Target the alarm panel with `neohub.bypass_zone`, `neohub.send_banner` or `neohub.buzzer`. Target a virtual contact with `neohub.set_virtual_zone` for open, tamper, fault, low battery, AC trouble and masked flags. The action editor lists the fields. |
| Python client | Discover capabilities, match command results to requests, refresh mappings on reconnect and handle late-arriving updates. Unknown output state remains unknown until reported. See [client notes](README_LIBRARY.md). |

Bypassing reduces protection. Changing a virtual contact or PGM can trigger physical equipment. Check the partition and all assigned slots before using a switch in an automation.

## Virtual keypad

Add this iframe card to a Sections dashboard. Replace the URL and integration ID with values reachable from the browser. Set the server's `Keypad__FrameOrigins` to the Home Assistant origin including scheme and port. Use HTTPS on both sides for an HTTPS dashboard.

```yaml
type: iframe
url: "https://panel.example.invalid/keypad/card/INTEGRATION_ID?matrix=true"
aspect_ratio: "125%"
grid_options:
  columns: 12
  rows: 11
```

The iframe shares the server keypad session. Keys start locked in each tab. Omit the matrix parameter for the plain LCD font. See [remaining work](TODO.md) and [offline regression tests](tests/README.md).
