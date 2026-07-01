$ErrorActionPreference = "Stop"
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Split-Path -Parent $AppRoot
Set-Location $AppRoot
$env:PDD_REPORT_ROOT = $DataRoot

# 记录 PID 供 manage_app.ps1 使用
$PidFile = Join-Path $AppRoot "data" "app.pid"
$null = New-Item -ItemType Directory -Force -Path (Split-Path $PidFile)

Write-Host "正在启动 拼多多商品推广自动分析程序..."
Write-Host "数据目录: $DataRoot"
Write-Host "访问地址: http://127.0.0.1:8766"
Write-Host "管理脚本: .\manage_app.ps1 (start/stop/status/restart/open)"
Write-Host "一键开关: .\toggle_app.ps1"
Write-Host ""

python -m uvicorn app.main:app --host 127.0.0.1 --port 8766
