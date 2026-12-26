# NeoHubPro integration remaining work

## Features

- Add an optional reusable dashboard template with entity selection and responsive keypad sizing.
- Improve diagnostics for unavailable mappings, unreported PGM state and unsupported server capabilities.
- Evaluate read-only PowerG and Corbus inventory entities after device identification is verified.

## Tests

- Cover PGM reassignment, grouped slots, timed reset, disconnect and missing feedback.
- Verify entity-registry continuity when upgrading an existing installation and reconnecting with a changed panel configuration.
- Check tile layouts, keypad audio restrictions, HTTPS embedding and touch controls on desktop and mobile.
- Verify active alarms, restored zones and retained alarm memory on additional panel models. Run the offline suites against supported Home Assistant releases.
