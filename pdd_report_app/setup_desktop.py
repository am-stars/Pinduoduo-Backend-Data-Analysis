"""Create desktop shortcut. Python handles Unicode paths correctly on Windows."""
import os, sys

def main():
    app_dir = os.path.dirname(os.path.abspath(__file__))
    vbs_path = os.path.join(app_dir, "toggle_app.vbs")

    if not os.path.exists(vbs_path):
        print(f"ERROR: toggle_app.vbs not found at {vbs_path}")
        return 1

    try:
        from win32com.client import Dispatch
        shell = Dispatch("WScript.Shell")
        desktop = shell.SpecialFolders("Desktop")
    except ImportError:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0, None, 0, buf)
        desktop = buf.value

    # Target shortcut names
    shortcuts = [
        ("PDD Report.lnk", "PDD Toggle - start/stop app"),
    ]

    # Remove all old shortcuts
    for f in os.listdir(desktop):
        fp = os.path.join(desktop, f)
        if not f.endswith(".lnk"):
            continue
        if "PDD" in f or "Report" in f or "Toggle" in f or "开关" in f or "报告" in f or "拼" in f:
            os.remove(fp)
            print(f"Removed: {f}")

    # Create shortcut pointing to toggle_app.vbs
    shortcut_path = os.path.join(desktop, "PDD Report.lnk")
    sc = shell.CreateShortCut(shortcut_path)
    sc.TargetPath = vbs_path
    sc.WorkingDirectory = app_dir
    sc.WindowStyle = 7
    sc.IconLocation = r"shell32.dll,28"
    sc.Description = "PDD Report - Double-click to start/stop"
    sc.Save()

    print(f"Created: PDD Report.lnk -> {vbs_path}")
    print("Done.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
