# NeoHubPro integration remaining work

## Features

- Add an optional reusable dashboard template with entity selection and responsive keypad sizing.
- Improve diagnostics for unavailable mappings, unreported PGM state and unsupported server capabilities.
- Verify PowerG battery and supervision reports on a populated panel. Confirm enrollment fingerprints survive device setting changes and slot moves.
- Check device registry migration on older Home Assistant releases. Parent linkage uses via_device_id.
- Keep signal levels and battery percentages unavailable until measurement units and device mappings are confirmed.

## Tests

- Cover PGM reassignment, grouped slots, timed reset, disconnect and missing feedback.
- Verify entity-registry continuity when upgrading an existing installation and reconnecting with a changed panel configuration.
- Check tile layouts, keypad audio restrictions, HTTPS embedding and touch controls on desktop and mobile.
- Verify active alarms, restored zones and retained alarm memory on additional panel models. Run the offline suites against supported Home Assistant releases.

## Live activity coverage

Cover bursts of live records, reconnects during exit delay and missing labels. Verify wireless key identity independently of the assigned user.
