# NeoHubPro for Home Assistant screenshots

[Back to the README](README.md) · HS3128 test bench · Device identifiers redacted

[Alarm dashboard](#alarm-dashboard) · [Panel device details](#panel-device-details) · [Corbus keypad diagnostics](#corbus-keypad-diagnostics)

## Alarm dashboard

The [example dashboard](examples/alarm-dashboard.yaml) puts partition controls, zone bypass, virtual contacts, programmable outputs and keypad diagnostics alongside the live virtual keypad. Replace the example entity IDs and iframe URL before use.

![Alarm dashboard in NeoHubPro for Home Assistant](docs/screenshots/alarm-dashboard.jpg)

## Panel device details

Open **Settings → Devices & services → NeoHubPro** and select the panel. This bench has ten entities on the panel device. Seven controls cover the partition, three bypass switches, two virtual contacts and one output. Three sensors report the zone states.

![Panel device details in NeoHubPro for Home Assistant](docs/screenshots/panel-device-details.jpg)

## Corbus keypad diagnostics

Select the keypad under **Connected devices** to see its three diagnostic entities. Supervision loss, tamper and trouble are separate from the ten panel entities. A clear trouble report alone does not establish connectivity.

![Corbus keypad diagnostics in NeoHubPro for Home Assistant](docs/screenshots/corbus-keypad-diagnostics.jpg)
