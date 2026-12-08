# Cover Me on Windows: .\cover.ps1 watch | cascade | move | race | cut | door
# Same subcommands and flags as python tools/cover.py.
$env:DO_NOT_TRACK = "1"
$py = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "py" }
& $py (Join-Path $PSScriptRoot "tools\cover.py") @args
exit $LASTEXITCODE
