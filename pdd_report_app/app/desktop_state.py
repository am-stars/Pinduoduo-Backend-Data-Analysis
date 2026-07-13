from __future__ import annotations

import os
from collections.abc import Callable

_show_callback: Callable[[], None] | None = None
_exit_callback: Callable[[], None] | None = None


def set_show_callback(callback: Callable[[], None]) -> None:
    global _show_callback
    _show_callback = callback


def set_exit_callback(callback: Callable[[], None]) -> None:
    global _exit_callback
    _exit_callback = callback


def show_window() -> bool:
    if _show_callback:
        _show_callback()
        return True
    return False


def exit_app() -> bool:
    if _exit_callback:
        _exit_callback()
        return True
    return False


def valid_token(value: str | None) -> bool:
    expected = os.environ.get("PDD_REPORT_DESKTOP_TOKEN")
    return bool(expected and value and value == expected)
