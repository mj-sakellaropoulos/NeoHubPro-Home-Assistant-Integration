# Use a locally cached Home Assistant image without network or configuration.
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$image = $env:HA_TEST_IMAGE
if (-not $image) { $image = 'ghcr.io/home-assistant/home-assistant:stable' }
docker run --rm --pull never --network none --mount "type=bind,source=$repo,target=/work,readonly" --workdir /work --entrypoint python $image -B -m unittest discover -s tests -v @args
exit $LASTEXITCODE
