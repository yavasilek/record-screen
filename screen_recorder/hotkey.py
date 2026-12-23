"""Register a single Windows shortcut without installing a keyboard hook."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

_MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
_KEYS = {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "pause": 0x13,
    "home": 0x24, "end": 0x23, "insert": 0x2D, "delete": 0x2E,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "page up": 0x21, "page down": 0x22, "print screen": 0x2C,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012


def parse_hotkey(value: str) -> tuple[int, int]:
    *names, key = (part.strip().lower() for part in value.split("+"))
    flags = 0
    for name in names:
        modifier = _MODIFIERS.get(name)
        if not modifier or flags & modifier:
            raise ValueError("Используйте Ctrl, Alt, Shift или Win без повторений.")
        flags |= modifier
    code = _KEYS.get(key)
    if len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    if code is None or (not flags and not 0x70 <= code <= 0x87):
        raise ValueError("Укажите сочетание с латинской буквой или цифрой, например Ctrl+Alt+R, либо F1–F24.")
    return flags, code


class GlobalHotkey:
    """The registering thread owns its message queue and unregisters on exit."""

    def __init__(self, value: str, on_press: Callable[[], None]) -> None:
        flags, code = parse_hotkey(value)
        if sys.platform != "win32":
            raise RuntimeError("Глобальная клавиша доступна только в Windows.")
        self._ready = threading.Event()
        self._error: Exception | None = None
        self._thread = threading.Thread(
            target=self._listen, args=(flags, code, on_press), name="record-hotkey", daemon=True
        )
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise self._error

    def _listen(self, flags: int, code: int, on_press: Callable[[], None]) -> None:
        try:
            user32 = ctypes.windll.user32
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            if not user32.RegisterHotKey(None, 1, flags | _MOD_NOREPEAT, code):
                raise RuntimeError("Сочетание занято или зарезервировано Windows. Выберите другое.")
        except Exception as exc:
            self._error = exc
            return
        finally:
            self._ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY and msg.wParam == 1:
                    on_press()
        finally:
            user32.UnregisterHotKey(None, 1)

    def close(self) -> None:
        if self._thread.is_alive():
            ctypes.windll.user32.PostThreadMessageW(self._thread.native_id, _WM_QUIT, 0, 0)
            self._thread.join(timeout=1)
