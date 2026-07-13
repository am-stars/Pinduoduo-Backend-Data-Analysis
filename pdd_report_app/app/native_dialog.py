from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


class NativeDialogError(RuntimeError):
    pass


def select_folder(initial_path: str | None = None) -> str | None:
    if sys.platform != "win32":
        raise NativeDialogError("原生文件夹选择仅支持 Windows")
    script = r"""
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object System.Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择拼多多截图文件夹'
$dialog.ShowNewFolderButton = $true
if ($env:PDD_PICKER_INITIAL -and (Test-Path -LiteralPath $env:PDD_PICKER_INITIAL)) {
  $dialog.SelectedPath = $env:PDD_PICKER_INITIAL
}
try {
  if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output $dialog.SelectedPath
  }
} finally {
  $dialog.Dispose()
}
"""
    env = os.environ.copy()
    if initial_path:
        env["PDD_PICKER_INITIAL"] = str(Path(initial_path))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=300,
            creationflags=flags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NativeDialogError(f"无法打开文件夹选择窗口：{exc}") from exc
    if completed.returncode != 0:
        raise NativeDialogError(completed.stderr.strip() or "文件夹选择窗口异常退出")
    selected = completed.stdout.strip()
    return str(Path(selected).resolve()) if selected else None
