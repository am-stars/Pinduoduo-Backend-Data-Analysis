$ErrorActionPreference = "Stop"
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Split-Path -Parent $AppRoot
Set-Location $AppRoot
$env:PDD_REPORT_ROOT = $DataRoot
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
