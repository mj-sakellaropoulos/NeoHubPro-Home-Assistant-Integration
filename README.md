# NeoHubPro for Home Assistant

Local push integration for the NeoHubPro alarm server, forked from [NeoHub Home Assistant Integration](https://github.com/BrianHumlicek/NeoHub-Home-Assistant-Integration). The Python client ships with this integration.

**Compatibility** — Only the HS3128 has been tested with the fork. Other PowerSeries Pro models and panels supported by upstream NeoHub are likely to work. Device capabilities and available controls vary. PGM feedback and broader hardware coverage still need validation.

[Feature guide](FEATURES.md) · [Screenshot gallery](SCREENSHOTS.md) · [Remaining work](TODO.md)

## Screenshots

| Alarm dashboard | Panel device details | Corbus keypad diagnostics |
| :---: | :---: | :---: |
| [<img src="docs/screenshots/alarm-dashboard.jpg" alt="Alarm dashboard" width="320">](SCREENSHOTS.md#alarm-dashboard) | [<img src="docs/screenshots/panel-device-details.jpg" alt="Panel device details" width="400">](SCREENSHOTS.md#panel-device-details) | [<img src="docs/screenshots/corbus-keypad-diagnostics.jpg" alt="Corbus keypad diagnostics" width="230">](SCREENSHOTS.md#corbus-keypad-diagnostics) |

[View all 3 screenshots](SCREENSHOTS.md)

## Install or upgrade

1. Start [NeoHubPro](https://github.com/mj-sakellaropoulos/NeoHubPro) and allow the panel to initialize. For automatic discovery of programmed outputs and virtual zones, configure installer access on the server.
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

## Panel activity and maintenance

These read-only features need a NeoHubPro server that sends panel diagnostics. They use the existing WebSocket and do not open an installer session or start a DLS download. Add, delete and program devices on the panel or in DLS5.

### Live event buffer and arm/disarm history

Enable event buffer reporting (0x0110) in NeoHubPro under **Event Buffer > Event Reporting Configuration**. The server defaults to read-only. To enable edits, set `EventReporting__AllowWrite=true` on NeoHubPro, read the configuration and explicitly save changes while disarmed. Each panel gets two additional event entities. The entities show the latest occurrence. Use the HA event bus for automations that need every record in a burst.

- **Event buffer** fires `neohub_event_buffer` for each incoming record, including unknown codes. Fields include `session_id`, `received_at`, `partition` (0 for system), `code`, `description`, `group`, `index` and hexadecimal `payload`. Undecodable records retain the payload.
- **Arm disarm** fires `neohub_arm_disarm` for each opening or closing group. It reports `session_id`, `partition`, `received_at`, `action` (arm or disarm), `codes` and optional `source`, `mode`, `user_number` and cached `user_name`. NeoHubPro groups compatible records for up to two seconds per partition. Conflicting values or a change of direction start another group. A user alone does not identify a keypad or key fob.

The server looks up a missing user label by slot during correlation. Blank or unavailable labels leave the user number intact. The alarm entity allows 500 ms for an exit delay to follow a direct transition from disarmed to armed. A reported delay immediately shows `arming`. An arm without a delay settles when the timer expires.

Example automation trigger for interactive arming

```yaml
triggers:
  - trigger: event
    event_type: neohub_arm_disarm
    event_data:
      action: arm
      source: interactive
```

Filter by `session_id` and `partition` for a specific panel and area. Only live traffic reaches these events. Offline periods, reconnects and manual history downloads do not backfill HA. Recorder history may contain user names and security activity.

### Wireless key events

The **Wireless key** event entity belongs to the panel. For automations, listen for `neohub_wireless_key` on the HA event bus. Each event has `session_id`, `partition`, `action`, `code` and `received_at`. Filter by session when using multiple panels.

```yaml
triggers:
  - trigger: event
    event_type: neohub_wireless_key
    event_data:
      session_id: "YOUR_SESSION_ID"
      partition: 1
      action: disarm
actions:
  - action: logbook.log
    data:
      name: Wireless key
      message: Partition 1 disarmed by wireless key
```

Supported actions are `arm`, `disarm`, `fire`, `medical`, `panic`, `fire_restore`, `medical_restore` and `panic_restore`. The panel must send a corresponding live event. These codes do not identify a fob slot, physical button, user or arming mode. A generic function key or user action is insufficient evidence. Full state refreshes and historical downloads never fire the event.

### Alarm source

**Active alarm zones** lists zones currently reporting an alarm. Its attributes include names and assigned partitions. Each partition alarm entity also exposes `alarm_sources` while it has matching active zones. Alarm memory alone never marks a zone active. **Last alarm source** retains the latest recognized live alarm for the current panel session, including the event code, partition and receipt time. An unknown source can mean the panel did not send a recognized alarm event.

### Trouble and maintenance

See the panel's **Diagnostic** section for AC, panel battery, charger, bell, communications, cellular, Ethernet, telephone line, service, clock, RF, bus, tamper, supervision, fire, CO, ground and auxiliary power trouble. **Any trouble** includes other confirmed conditions too. The `reports` attribute identifies the source classes, slots and reasons. Panel battery and AC indicators use system-class reports. Tamper and supervision aggregate all reporting devices.

A confirmed fault stays visible during partial coverage. Unconfirmed conditions and the total count are unknown until health coverage is complete. **Panel connected** describes the HA-to-panel path through NeoHubPro. Other diagnostics include initialization, session start, last inventory and trouble summary times, incomplete scans, tracked zone count, physical device count and active trouble count. Timestamps track server observations, not panel uptime.

## Enrolled devices

NeoHubPro publishes individual Corbus and PowerG devices through the existing WebSocket connection. A PowerG device appears under its identified host, which can be a wired RF keypad. Devices without a known host appear directly under the panel. Each device has diagnostic binary sensors for trouble, tamper and supervision loss. PowerG devices and Corbus power supplies also expose low battery. The trouble entity includes the current slot, bus, section, address, scan timestamps, completeness and active trouble labels. Wireless zones include zone number and name.

Each wireless device with a decoded ID has a **PowerG ID** sensor under **Diagnostic**. It displays the enrollment ID with leading zeros and becomes unavailable when the enrollment disappears or the connection drops.

For supported enrollments the trouble entity also exposes `powerg_id` (package QR field `g`), `powerg_label_code` (field `q`) and `device_model`. Known model matches appear in device details. The manufacturing serial is separate and remains untouched. The existing enrollment fingerprint still identifies devices and entities. Redact these identifying attributes before sharing diagnostics.

The integration discovers devices after startup and on inventory updates. A disconnected panel or removed enrollment makes its entities unavailable. Missing health data can leave a sensor unknown. A clear supervision alarm does not establish connectivity. Battery percentages and signal measurements are not inferred.

Identity uses the panel, bus and enrollment fingerprint. Moving slots preserves the entity IDs when the enrollment bytes remain unchanged. Replacing a device with a different enrollment creates separate entities. Older servers without device inventory continue to work.

### Alarm dashboard

Use the [Activity card](FEATURES.md#activity-dashboard) to browse arm/disarm summaries and individual panel events together. The card includes time ranges, search, partition filtering, pagination and expandable details. It uses Home Assistant history and requires no separate card download.

The [example dashboard](examples/alarm-dashboard.yaml) includes alarm controls, panel activity, zone and output tiles, three keypad diagnostic tiles and the virtual keypad. Replace example entity IDs with those from your device registry and use a browser-accessible NeoHubPro URL with the correct panel session ID. The example uses a wired keypad. Add a low battery tile only for devices with that entity.

The HS3128 bench registered a Corbus keypad under the panel with trouble, tamper and supervision loss sensors. Enrollment and a clear trouble summary do not verify that the keypad is responding. PowerG enrollment and real fault transitions still need hardware coverage.
