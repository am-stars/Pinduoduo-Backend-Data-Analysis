$ErrorActionPreference = "Stop"

$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Split-Path -Parent $AppRoot
$Port = 8765
$Url = "http://127.0.0.1:$Port"
$PidFile = Join-Path $AppRoot "data\app.pid"
$LogDir = Join-Path $AppRoot "data"
$OutLog = Join-Path $LogDir "launcher.out.log"
$ErrLog = Join-Path $LogDir "launcher.err.log"

function Get-ProjectListener {
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
}

function Show-Message($Text, $Title = "拼多多分析项目开关") {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($Text, $Title, "OK", "Information") | Out-Null
}

function Ask-YesNo($Text, $Title = "拼多多分析项目开关") {
    Add-Type -AssemblyName PresentationFramework
    $result = [System.Windows.MessageBox]::Show($Text, $Title, "YesNo", "Question")
    return $result -eq "Yes"
}

function Start-Project {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $command = @"
`$env:PDD_REPORT_ROOT = '$DataRoot'
Set-Location '$AppRoot'
python -m uvicorn app.main:app --host 127.0.0.1 --port $Port
"@
    $proc = Start-Process -FilePath "powershell.exe" `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $command) `
        -WindowStyle Hidden `
        -RedirectStandardOutput $OutLog `
        -RedirectStandardError $ErrLog `
        -PassThru
    $proc.Id | Set-Content -LiteralPath $PidFile -Encoding ASCII
    Start-Sleep -Seconds 2
    $listener = Get-ProjectListener
    if ($listener) {
        Start-Process $Url
        Show-Message "项目已启动。`n管理页面：$Url"
    } else {
        $err = if (Test-Path -LiteralPath $ErrLog) { Get-Content -LiteralPath $ErrLog -Raw } else { "" }
        Show-Message "项目启动失败，请查看日志：`n$ErrLog`n`n$err" "启动失败"
    }
}

function Stop-Project($ProcessId) {
    Stop-Process -Id $ProcessId -Force
    if (Test-Path -LiteralPath $PidFile) {
        Remove-Item -LiteralPath $PidFile -Force
    }
    Show-Message "项目已关闭。"
}

$listener = Get-ProjectListener
if ($listener) {
    $processId = [int]$listener.OwningProcess
    if (Ask-YesNo "项目当前正在运行。`n端口：$Port`n进程：$processId`n`n是否关闭项目？") {
        Stop-Project $processId
    } else {
        Start-Process $Url
    }
} else {
    Start-Project
}

