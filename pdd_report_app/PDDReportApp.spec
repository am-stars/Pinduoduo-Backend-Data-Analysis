from PyInstaller.utils.hooks import collect_all, collect_submodules

webview_datas, webview_bins, webview_hidden = collect_all('webview')
a = Analysis(
    ['desktop.py'], pathex=['.'],
    binaries=webview_bins,
    datas=webview_datas + [('app/templates', 'app/templates'), ('app/static', 'app/static'), ('assets', 'assets')],
    hiddenimports=webview_hidden + collect_submodules('uvicorn') + ['pystray._win32'],
    excludes=['PyQt5','PyQt6','PySide2','PySide6','cefpython3','tkinter'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PDDReportApp', debug=False, bootloader_ignore_signals=False, strip=False, upx=True, console=False, icon='assets/app.ico', version='version_info.txt')
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name='PDDReportApp')
