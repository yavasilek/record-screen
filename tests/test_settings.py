import json
import sys

import pytest

from screen_recorder.config import HOTKEY
from screen_recorder.hotkey import GlobalHotkey, parse_hotkey
from screen_recorder.settings import (
    AppSettings,
    TRAY_BEHAVIOR_CLOSE,
    TRAY_BEHAVIOR_NONE,
    load_settings,
    save_settings,
)


def test_load_settings_returns_defaults_when_file_is_missing(tmp_path):
    settings = load_settings(tmp_path / "missing.json")

    assert settings == AppSettings()


def test_save_and_load_settings_roundtrip(tmp_path):
    path = tmp_path / "RecordScreen.settings.json"
    expected = AppSettings(hotkey="ctrl+shift+f9", tray_behavior=TRAY_BEHAVIOR_CLOSE)

    save_settings(expected, path)

    assert load_settings(path) == expected


def test_load_settings_ignores_invalid_values(tmp_path):
    path = tmp_path / "RecordScreen.settings.json"
    path.write_text(json.dumps({"hotkey": "  ", "tray_behavior": "bad"}), encoding="utf-8")

    settings = load_settings(path)

    assert settings.hotkey == HOTKEY
    assert settings.tray_behavior == TRAY_BEHAVIOR_NONE


def test_capture_preferences_roundtrip_and_legacy_file(tmp_path):
    path = tmp_path / "prefs"
    path.write_text('{"tray_behavior":"close","hotkey":"Ctrl+F9"}', encoding="utf-8")
    assert load_settings(path) == AppSettings(hotkey="ctrl+f9", tray_behavior="close")
    updated = AppSettings(microphone=False, system_audio=False, show_cursor=False, fps=60)
    save_settings(updated, path)
    assert load_settings(path) == updated


def test_invalid_values_cannot_become_shortcuts_or_fps(tmp_path):
    path = tmp_path / "prefs"
    for data in (b"\xff", b"[" * 2000, b"x" * 65537, b'{"fps": 400, "microphone": 1, "hotkey": "a"}'):
        path.write_bytes(data)
        assert load_settings(path) == AppSettings()


def test_failed_atomic_write_leaves_original_and_no_temp(tmp_path, monkeypatch):
    path = tmp_path / "prefs"
    save_settings(AppSettings(microphone=False), path)

    def fail(*_):
        raise PermissionError()

    monkeypatch.setattr("screen_recorder.settings.os.replace", fail)
    with pytest.raises(PermissionError):
        save_settings(AppSettings(), path)
    assert list(tmp_path.iterdir()) == [path]
    assert not load_settings(path).microphone


@pytest.mark.parametrize("value", ["", "any+g", "ctrl+ctrl+g", "r", "alt+shift", "f25", "ctrl+ф", "ctrl+alt+a,b"])
def test_invalid_shortcut_rejected(value):
    with pytest.raises(ValueError):
        parse_hotkey(value)


def test_supported_shortcuts():
    assert parse_hotkey("  Ctrl + Alt + Shift + R") == (7, ord("R"))
    assert parse_hotkey("f9") == (0, 0x78)
    assert parse_hotkey("alt+space") == (1, 0x20)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows hotkeys")
def test_windows_hotkey_can_be_released_and_registered_again():
    for _ in range(2):
        shortcut = GlobalHotkey("ctrl+alt+shift+f19", lambda: None)
        try:
            with pytest.raises(RuntimeError):
                GlobalHotkey("ctrl+alt+shift+f19", lambda: None)
        finally:
            shortcut.close()
        assert not shortcut._thread.is_alive()
