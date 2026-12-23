from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import DEFAULT_FPS, HOTKEY, PROJECT_ROOT
from .hotkey import parse_hotkey

FRAME_RATES = (15, 20, 30, 60)

SETTINGS_FILE = "RecordScreen.settings.json"
SETTINGS_PATH = PROJECT_ROOT / SETTINGS_FILE

TRAY_BEHAVIOR_NONE = "none"
TRAY_BEHAVIOR_CLOSE = "close"
TRAY_BEHAVIOR_MINIMIZE = "minimize"
TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE = "close_and_minimize"

VALID_TRAY_BEHAVIORS = {
    TRAY_BEHAVIOR_NONE,
    TRAY_BEHAVIOR_CLOSE,
    TRAY_BEHAVIOR_MINIMIZE,
    TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE,
}


@dataclass(frozen=True)
class AppSettings:
    hotkey: str = HOTKEY
    tray_behavior: str = TRAY_BEHAVIOR_NONE
    system_audio: bool = True
    microphone: bool = True
    show_cursor: bool = True
    fps: int = DEFAULT_FPS


def load_settings(path: Path = SETTINGS_PATH) -> AppSettings:
    try:
        with path.open("rb") as source:
            data = source.read(65537)
        if len(data) > 65536:
            return AppSettings()
        raw = json.loads(data.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return AppSettings()

    if not isinstance(raw, dict):
        return AppSettings()

    def flag(key: str) -> bool:
        value = raw.get(key)
        return value if isinstance(value, bool) else True

    fps = raw.get("fps")
    return AppSettings(
        hotkey=_clean_hotkey(raw.get("hotkey")),
        tray_behavior=_clean_tray_behavior(raw.get("tray_behavior")),
        system_audio=flag("system_audio"),
        microphone=flag("microphone"),
        show_cursor=flag("show_cursor"),
        fps=fps if type(fps) is int and fps in FRAME_RATES else DEFAULT_FPS,
    )


def save_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False, mode="w", encoding="utf-8"
    )
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(asdict(settings), stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _clean_hotkey(value: Any) -> str:
    if not isinstance(value, str):
        return HOTKEY
    hotkey = value.strip().lower()
    try:
        parse_hotkey(hotkey)
    except ValueError:
        return HOTKEY
    return hotkey


def _clean_tray_behavior(value: Any) -> str:
    if not isinstance(value, str):
        return TRAY_BEHAVIOR_NONE
    return value if value in VALID_TRAY_BEHAVIORS else TRAY_BEHAVIOR_NONE
