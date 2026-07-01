#Requires -Version 5.1
<#
.SYNOPSIS
    拼多多商品推广自动分析程序 — 启动/停止/状态管理
.DESCRIPTION
    Start, Stop, Restart, Status — 管理本机 Web 服务的生命周期。
    进程 PID 会记录到 data/app.pid，用于停止和状态检测。
.EXAMPLE
    .\manage_app.ps1 start
    .\manage_app.ps1 stop
    .\manage_app.ps1 status
    .\manage_app.ps1 restart
    .\manage_app.ps1 open
#>

param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "open")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Stop"
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DataRoot = Split-Path -Parent $AppRoot
$PidFile = Join-Path $AppRoot "data" "app.pid"
$Port = 8766
$HostAddr = "127.0.0.1"
$WebUrl = "http://${HostAddr}:${Port}"

# Ensure data dir exists
$null = New-Item -ItemType Directory -Force -Path (Join-Path $AppRoot "data")

function Write-Status($msg, $color = "White") {
    Write-Host "[$((Get-Date).ToString('HH:mm:ss'))] " -NoNewline -ForegroundColor Gray
    Write-Host $msg -ForegroundColor $color
}

function Get-SavedPid {
    if (Test-Path $PidFile) {
        $raw = Get-Content $PidFile -Raw
        $pid = $raw.Trim()
        if ($pid -match '^\d+$') { return [int]$pid }
    }
    return $null
}

function Test-ProcessAlive($pid) {
    if (-not $pid) { return $false }
    try {
        $proc = Get-Process -Id $pid -ErrorAction Stop
        return $proc -ne $null -and -not $proc.HasExited
    } catch { return $false }
}

function Test-PortListening {
    $listener = netstat -ano 2>$null | Select-String "${HostAddr}:${Port}"
    return $listener -ne $null
}

function Get-ProcessInfo {
    $savedPid = Get-SavedPid
    $procAlive = Test-ProcessAlive $savedPid
    $portOpen = Test-PortListening

    # Try to find by port if saved PID is stale
    if (-not $procAlive -and $portOpen) {
        $line = netstat -ano 2>$null | Select-String "${HostAddr}:${Port}" | Select-Object -First 1
        if ($line) {
            $parts = $line.ToString().Trim() -split '\s+'
            $pidFromPort = [int]$parts[-1]
            if (Test-ProcessAlive $pidFromPort) {
                $savedPid = $pidFromPort
                $procAlive = $true
            }
        }
    }
    return @{
        Pid       = $savedPid
        Alive     = $procAlive
        PortOpen  = $portOpen
    }
}

# ── Actions ──────────────────────────────────────────────

switch ($Action) {
    "start" {
        $info = Get-ProcessInfo
        if ($info.Alive) {
            Write-Status "应用已在运行中 (PID: $($info.Pid), $WebUrl)" "Yellow"
            Write-Status "如需重启请运行: .\manage_app.ps1 restart" "Gray"
            exit 0
        }

        Write-Status "正在启动应用..." "Cyan"
        $env:PDD_REPORT_ROOT = $DataRoot

        $proc = Start-Process -FilePath "python" `
            -ArgumentList "-m", "uvicorn", "app.main:app", "--host", $HostAddr, "--port", $Port `
            -WorkingDirectory $AppRoot `
            -WindowStyle Hidden `
            -PassThru

        $proc.Id | Out-File -FilePath $PidFile -NoNewline
        Write-Status "已启动 (PID: $($proc.Id))" "Green"
        Write-Status "等待服务就绪..." "Gray"

        # Wait for port to open, up to 10 seconds
        $ready = $false
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-PortListening) {
                $ready = $true
                break
            }
        }
        if ($ready) {
            Write-Status "服务就绪 → $WebUrl" "Green"
        } else {
            Write-Status "服务可能尚未就绪，请稍后手动访问 $WebUrl" "Yellow"
        }
    }

    "stop" {
        $info = Get-ProcessInfo
        if (-not $info.Alive -and -not $info.PortOpen) {
            Write-Status "应用未在运行" "Yellow"
            if (Test-Path $PidFile) { Remove-Item $PidFile -Force }
            exit 0
        }

        Write-Status "正在停止应用..." "Cyan"
        if ($info.Pid) {
            try {
                Stop-Process -Id $info.Pid -Force -ErrorAction Stop
                Write-Status "已停止进程 PID: $($info.Pid)" "Green"
            } catch {
                Write-Status "无法停止进程 PID: $($info.Pid)，尝试强制终止..." "Red"
                & taskkill /F /PID $info.Pid 2>$null
            }
        }

        # Clean up
        if (Test-Path $PidFile) { Remove-Item $PidFile -Force }

        # Verify port is free
        Start-Sleep -Seconds 1
        if (Test-PortListening) {
            Write-Status "端口 $Port 仍被占用，尝试释放..." "Yellow"
            $line = netstat -ano 2>$null | Select-String "${HostAddr}:${Port}" | Select-Object -First 1
            if ($line) {
                $parts = $line.ToString().Trim() -split '\s+'
                & taskkill /F /PID $parts[-1] 2>$null
            }
        }
        Write-Status "应用已停止" "Green"
    }

    "restart" {
        Write-Status "正在重启应用..." "Cyan"
        & $MyInvocation.MyCommand.Path stop
        Start-Sleep -Seconds 2
        & $MyInvocation.MyCommand.Path start
    }

    "status" {
        $info = Get-ProcessInfo
        Write-Host ""
        Write-Host "═══════════════════════════════════" -ForegroundColor DarkCyan
        Write-Host "  拼多多商品推广自动分析程序" -ForegroundColor White
        Write-Host "═══════════════════════════════════" -ForegroundColor DarkCyan
        Write-Host ""

        if ($info.Alive) {
            Write-Host "  状态: " -NoNewline
            Write-Host "● 运行中" -ForegroundColor Green
            Write-Host "  PID :  $($info.Pid)" -ForegroundColor White
        } elseif ($info.PortOpen) {
            Write-Host "  状态: " -NoNewline
            Write-Host "● 端口被占用 (进程未知)" -ForegroundColor Yellow
        } else {
            Write-Host "  状态: " -NoNewline
            Write-Host "● 未运行" -ForegroundColor Red
        }

        if ($info.PortOpen) {
            Write-Host "  地址:  $WebUrl" -ForegroundColor White
        }

        Write-Host "  端口:  $Port" -ForegroundColor Gray
        Write-Host "  数据:  $DataRoot" -ForegroundColor Gray
        Write-Host ""
        Write-Host "───────────────────────────────────" -ForegroundColor DarkGray
        Write-Host "  start   " -NoNewline -ForegroundColor Green
        Write-Host " 启动    " -NoNewline
        Write-Host "stop   " -NoNewline -ForegroundColor Red
        Write-Host " 停止    " -NoNewline
        Write-Host "restart " -NoNewline -ForegroundColor Yellow
        Write-Host " 重启" -NoNewline
        Write-Host ""
        Write-Host "  status  " -NoNewline -ForegroundColor Cyan
        Write-Host " 状态    " -NoNewline
        Write-Host "open   " -NoNewline -ForegroundColor Magenta
        Write-Host " 打开页面" -NoNewline
        Write-Host ""
        Write-Host "───────────────────────────────────" -ForegroundColor DarkGray
        Write-Host ""
    }

    "open" {
        $info = Get-ProcessInfo
        if (-not $info.PortOpen) {
            Write-Status "应用未运行，请先启动: .\manage_app.ps1 start" "Red"
            exit 1
        }
        Write-Status "正在打开 $WebUrl ..." "Cyan"
        Start-Process $WebUrl
        Write-Status "已在浏览器中打开" "Green"
    }

    default {
        Write-Host "用法: .\manage_app.ps1 {start|stop|restart|status|open}" -ForegroundColor Yellow
    }
}
