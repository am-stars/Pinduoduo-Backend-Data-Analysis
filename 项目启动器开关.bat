@echo off
setlocal
set "SCRIPT=%~dp0pdd_report_app\project_switch.ps1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%"
endlocal
