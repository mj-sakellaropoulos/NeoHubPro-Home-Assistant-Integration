# NeoHubPro for Home Assistant feature guide

[Installation](README.md) · [Screenshots](SCREENSHOTS.md) · [Example dashboard](examples/alarm-dashboard.yaml) · [Open work](TODO.md)

The integration receives updates over a local WebSocket. One connection can expose multiple panels. Select the intended panel and partition when configuring automations. Hardware validation is limited to the HS3128.

## Find the right entity

| Entity | Use | Important detail |
| --- | --- | --- |
| Alarm control panel | Arm home, away or night and disarm | One entity per partition. Inspect alarm memory and active sources separately. |
| Zone binary sensor | Track open and closed contacts | A zone opening alone does not establish an alarm. |
| Bypass switch | Bypass or restore a single-partition zone | Use the explicit partition action for supported shared zones. |
| Virtual contact switch | Open or restore a mapped contact | Mapping changes can make the old switch unavailable. |
| Command output switch | Operate a partition output group | All mapped slots respond together. Feedback can be unknown. |
| Active alarm zones | Identify zones currently in alarm | Attributes include labels and assigned partitions. |
| Last alarm source | Inspect the latest recognized alarm | Retained for the panel session, including after a restore |
| Event buffer | Inspect the latest live panel record | Use the event bus for bursts of records. |
| Arm disarm | See one summary per opening or closing group | User, source and mode may arrive separately. |
| Wireless key | Track explicitly reported remote actions | The action alone does not identify a particular remote. |

## Partition timing

A panel can announce an armed mode just before its exit delay starts. For a direct disarmed-to-armed transition, the entity waits up to 500 ms for that follow-up. Repeated armed updates share the same deadline. An exit delay publishes `arming` immediately. A disarm, pending alarm, triggered alarm or disconnect cancels the pending mode.

A normal delayed Away cycle appears as `disarmed` → `arming` → `armed_away`. An immediate arm settles when the short wait expires. The final transition from arming to armed does not incur a second wait.

## Live activity and automations

Use [Event Reporting Configuration](https://github.com/mj-sakellaropoulos/NeoHubPro/blob/master/docs/EventBuffer.md#reporting-configuration) on the server to check the panel event buffer flag. A partition can change state even when this separate stream is disabled.

| Home Assistant event | Frequency | Useful fields |
| --- | --- | --- |
| `neohub_event_buffer` | Every live record, including unknown codes | `code`, `description`, `group`, `index`, `payload` |
| `neohub_arm_disarm` | One per correlated opening or closing | `action`, `source`, `mode`, `user_number`, `user_name`, `codes` |
| `neohub_wireless_key` | Each recognized wireless key action or restore | `action`, `code` |

Use `session_id` and `partition` to scope each trigger. The receipt time is `received_at`. Partition zero denotes a system record. An undecodable record can lack a partition or code. History downloads do not replay missed events into automations.

### Example of one action

A closing by interactive control, a closing by user 1 and an Away mode report produce three raw records. The server waits up to two seconds to combine compatible reports into one summary. Use the summary alone for a single notification.

```yaml
alias: Record interactive Away arming
triggers:
  - trigger: event
    event_type: neohub_arm_disarm
    event_data:
      session_id: "REPLACE_WITH_INTEGRATION_NUMBER"
      partition: 1
      action: arm
      source: interactive
      mode: away
actions:
  - action: logbook.log
    data:
      name: Alarm
      message: >-
        {% set e = trigger.event.data %}
        Away arming reported by {{ e.get('user_name') or
        ('user ' ~ e.user_number if e.get('user_number') else 'an unknown user') }}
```

The server can fetch a missing label without reading all users. A blank label, a busy panel or a timeout can leave only the number. The assigned user cannot establish a specific wireless key ID. Event attributes and Recorder history may reveal names or routines. Limit access accordingly.

## Daily controls

Use **Developer Tools > Actions** to inspect the available fields and targets.

- `neohub.bypass_zone` selects a zone and partition. Bypassing reduces protection.
- `neohub.set_virtual_zone` sets virtual contact flags including open, tamper, fault, low battery, AC trouble and masked. A change can trigger an alarm.
- `neohub.send_banner` sends keypad text to the selected target. Physical and virtual displays may render the same message differently.
- `neohub.buzzer` requests audible keypad feedback.

Review virtual slot and output assignments in NeoHubPro before building automations. Physical equipment may operate even when state feedback is unavailable. Device enrollment and installer programming stay outside Home Assistant.

## Devices and diagnostics

Open the panel under **Settings > Devices & services**. Corbus modules and PowerG enrollments appear as individual devices when inventory is available. A wireless device can appear under a host integrated into a keypad. Slot moves retain identity when the enrollment fingerprint is unchanged.

- **Device diagnostics** show trouble, tamper, supervision loss and supported low-battery reports. The PowerG ID sensor preserves leading zeros. Signal strength and battery percentages are not inferred.
- **Panel troubles** cover power, communications, service, clock, radio, bus, tamper, supervision and other reported conditions. Inspect the reports attribute for the affected slot and reason.
- **Maintenance** includes connection and initialization, last inventory and health refresh, incomplete coverage and tracked counts. Startup inventory can wait until disarm. Confirmed faults remain visible during partial reads.

## Activity dashboard

The integration loads the card automatically when the Home Assistant frontend is available. Restart Home Assistant after installing the files and refresh the browser. The [example dashboard](examples/alarm-dashboard.yaml) includes a full-width Activity view. To add the card to another dashboard, replace the example entity IDs with the two event entities for the same panel.

```yaml
type: custom:neohub-activity
arm_disarm: event.living_room_example_panel_arm_disarm
event_buffer: event.living_room_example_panel_event_buffer
page_size: 8
```

The card opens on the last 24 hours. Choose one hour, one day, three days or seven days. Both tables share the search and partition filters. Search for a code to match both individual events and the summaries containing that code. Each table has independent pagination. Select a row to reveal its attributes, including the original receipt time, component codes or raw payload.

Times in the tables reflect when Home Assistant recorded each event. A summary can appear about two seconds after its component records. The card uses the signed-in user's access to History and updates as the entities change. The History integration and Recorder must retain both entities for historical browsing. A manual panel history download does not populate these tables.

## Dashboard and troubleshooting

Replace the example entity IDs with IDs from your registry. The panel activity tiles show the latest occurrence. Open the entity history for earlier occurrences retained by Recorder. Use the [keypad card instructions](README.md#virtual-keypad) for the browser URL, permitted frame origins and sizing. Key entry starts locked in each browser.

| Symptom | Check |
| --- | --- |
| Partition works but event entities remain unknown | Check live reporting and wait for a new record after the connection becomes ready. |
| Raw records appear without a summary | Only recognized opening and closing codes participate in correlation. |
| Keypad iframe is blank | Check browser reachability, HTTPS and frame origin settings independently of the HA server connection. |
| Device diagnostics are unknown | Check the last complete inventory and health scan before treating a missing report as clear. |
