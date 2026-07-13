$ErrorActionPreference = "Stop"
$AppRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $AppRoot
$Version = (Get-Content -Raw -LiteralPath (Join-Path $AppRoot "..\VERSION")).Trim()

python scripts\generate_assets.py
python -m pytest -q
python -m PyInstaller --noconfirm --clean PDDReportApp.spec

$Tools = Join-Path $AppRoot "build\tools"
New-Item -ItemType Directory -Force -Path $Tools | Out-Null
$WebView = Join-Path $Tools "MicrosoftEdgeWebview2Setup.exe"
if (-not (Test-Path -LiteralPath $WebView)) {
    Invoke-WebRequest -UseBasicParsing "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $WebView
}

$InnoCandidates = @("C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe", (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"))
$Iscc = $InnoCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $Iscc) {
    winget install --id JRSoftware.InnoSetup --exact --silent --accept-package-agreements --accept-source-agreements
    $Iscc = $InnoCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $Iscc) { throw "Inno Setup compiler not found" }
& $Iscc "/DAppVersion=$Version" installer.iss

$InstallerName = "PDDReportApp-$Version-x64-Setup.exe"
$Installer = Join-Path $AppRoot "dist\installer\$InstallerName"
$Hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $Installer).Hash.ToLowerInvariant()
"$Hash  $InstallerName" | Set-Content -Encoding ASCII -LiteralPath "$Installer.sha256"
Write-Host "Built: $Installer"
