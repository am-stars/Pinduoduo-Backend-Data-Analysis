from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


APP_NAME = "PDDReportApp"


def _documents() -> Path:
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"


PRIVATE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / APP_NAME
os.environ.setdefault("PDD_REPORT_DESKTOP", "1")
os.environ.setdefault("PDD_REPORT_ROOT", str(_documents() / "拼多多分析数据"))
os.environ.setdefault("PDD_REPORT_DATA_DIR", str(PRIVATE_DIR / "data"))
os.environ.setdefault("PDD_REPORT_LOGS_DIR", str(PRIVATE_DIR / "logs"))


def _notify_existing() -> bool:
    session = PRIVATE_DIR / "session.json"
    try:
        data = json.loads(session.read_text(encoding="utf-8"))
        import httpx
        response = httpx.post(
            f"http://127.0.0.1:{int(data['port'])}/api/desktop/show",
            headers={"X-Desktop-Token": str(data["token"])}, timeout=3,
        )
        return response.is_success
    except Exception:
        return False


def _acquire_single_instance() -> int | None:
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\PDDReportApp-2")
    if ctypes.windll.kernel32.GetLastError() == 183:
        _notify_existing()
        return None
    return handle


def _available_port() -> int:
    for port in range(8765, 8800):
        with socket.socket() as sock:
            try: sock.bind(("127.0.0.1", port))
            except OSError: continue
            return port
    raise RuntimeError("没有可用的本地端口（8765-8799）")


def _icon_image():
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGBA", (256, 256), (79, 70, 229, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, 248, 248), radius=62, fill=(79, 70, 229), outline=(145, 137, 255), width=7)
    try: font = ImageFont.truetype("segoeuib.ttf", 142)
    except OSError: font = ImageFont.load_default()
    box = draw.textbbox((0, 0), "P", font=font)
    draw.text(((256 - (box[2]-box[0]))/2, (256-(box[3]-box[1]))/2-10), "P", font=font, fill="white")
    return image


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--background", action="store_true")
    args, _ = parser.parse_known_args()
    mutex = _acquire_single_instance()
    if mutex is None:
        return 0
    PRIVATE_DIR.mkdir(parents=True, exist_ok=True)
    (PRIVATE_DIR / "logs").mkdir(parents=True, exist_ok=True)
    port = _available_port()
    token = secrets.token_urlsafe(32)
    os.environ["PDD_REPORT_DESKTOP_TOKEN"] = token
    session_path = PRIVATE_DIR / "session.json"
    session_path.write_text(json.dumps({"port": port, "token": token}), encoding="utf-8")

    import uvicorn
    from app.main import app
    from app.config import CONFIG
    from app.desktop_state import set_exit_callback, set_show_callback

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", log_config=None))
    server_thread = threading.Thread(target=server.run, name="pdd-api", daemon=True)
    server_thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        if server.started: break
        time.sleep(.05)

    import pystray
    import webview

    exiting = threading.Event()
    window_ref: dict[str, object] = {}

    def show(*_):
        window = window_ref.get("window")
        if window:
            window.show()
            window.restore()

    def open_browser(*_): webbrowser.open(url)
    def open_path(path: Path): os.startfile(str(path))

    def quit_app(icon=None, _item=None):
        exiting.set()
        server.should_exit = True
        if icon: icon.stop()
        window = window_ref.get("window")
        if window:
            try: window.destroy()
            except Exception: pass

    menu = pystray.Menu(
        pystray.MenuItem("打开控制台", show, default=True),
        pystray.MenuItem("在浏览器中打开", open_browser),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("业务数据目录", lambda *_: open_path(CONFIG.root_dir)),
        pystray.MenuItem("报告目录", lambda *_: open_path(CONFIG.reports_dir)),
        pystray.MenuItem("日志目录", lambda *_: open_path(CONFIG.logs_dir)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出程序", quit_app),
    )
    tray = pystray.Icon(APP_NAME, _icon_image(), "拼多多商品推广分析", menu)
    tray_thread = threading.Thread(target=tray.run, name="pdd-tray", daemon=True)
    tray_thread.start()

    window = webview.create_window("拼多多商品推广分析", url, width=1280, height=820, min_size=(1024, 680), hidden=args.background)
    window_ref["window"] = window
    set_show_callback(show)
    set_exit_callback(lambda: quit_app(tray))

    def on_closing():
        if exiting.is_set(): return True
        window.hide()
        try: tray.notify("程序仍在后台运行，定时任务不会中断。", "拼多多商品推广分析")
        except Exception: pass
        return False

    window.events.closing += on_closing
    try:
        webview.start(gui="edgechromium", storage_path=str(PRIVATE_DIR / "webview"), private_mode=False)
    except Exception:
        open_browser()
        while not exiting.wait(.5): pass
    finally:
        server.should_exit = True
        tray.stop()
        session_path.unlink(missing_ok=True)
        ctypes.windll.kernel32.ReleaseMutex(mutex)
        ctypes.windll.kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
