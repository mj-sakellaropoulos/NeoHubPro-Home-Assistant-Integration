# Offline regression tests

Run from the integration repository in PowerShell with Docker Desktop in Linux container mode.

```powershell
pwsh -NoProfile -File ./tests/run.ps1
pwsh -NoProfile -File ./tests/run.ps1 -k reconnect
```

The runner uses the locally cached stable Home Assistant image by default. Set HA_TEST_IMAGE to select a different cached image. It never pulls an image. It mounts this repository read-only in a disposable container with external networking disabled. The Home Assistant configuration, recorder and panel are not used. No pytest installation is required.

The client tests exercise aiohttp against a temporary loopback WebSocket server. Command payloads use synthetic codes. Integration tests use Home Assistant's entity classes with simulated config entries, dispatcher and coordinator dependencies. The fixture models one partition and zones 1, 10 and 11. These tests verify the Python contract, not physical panel operation or the live Home Assistant UI.

Inside a development environment with Home Assistant and aiohttp already installed, the equivalent command is `python -B -m unittest discover -s tests -v`. The initial suite was verified on Home Assistant 2026.12.3.
