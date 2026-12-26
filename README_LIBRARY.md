# Python client for NeoHubPro

The integration bundles the client under `custom_components/neohub/pyneohub`. No extra installation is required inside Home Assistant. To use this checkout in a separate Python 3.11 or newer virtual environment run `python -m pip install .` from the repository root. The import remains `pyneohub`.

The client connects to the server's WebSocket endpoint, obtains a full session snapshot and applies incremental changes. Subscribe to connection, partition, zone, virtual contact and PGM updates before connecting. Recheck availability after a disconnect.

## Extended controls

The server advertises supported actions in the full snapshot. A command result is paired with its request ID. If completion is uncertain, inspect the panel before trying again.

| Operation | Required target |
| --- | --- |
| Zone bypass | Session, partition and zone |
| Banner and buzzer | Session, partition and optional keypad selection |
| Virtual contact | Session, slot and expected zone number |
| Programmable output | Session, partition, command output and expected physical slots |

Reported states and last requested values have different meanings. An acknowledged write alone does not confirm an output transition. Never log a full session or access code when diagnosing commands.

See [setup](README.md), [offline tests](tests/README.md) and [license](LICENSE).
