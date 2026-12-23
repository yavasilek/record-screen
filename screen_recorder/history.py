"""List only finished, local videos. Do not probe or decode user files."""

from __future__ import annotations

import heapq
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Video:
    path: Path
    modified: float
    size: int

    @property
    def size_text(self) -> str:
        if self.size < 1024**2:
            return f"{self.size // 1024} КБ"
        if self.size < 1024**3:
            return f"{self.size / 1024**2:.1f} МБ"
        return f"{self.size / 1024**3:.2f} ГБ"

    @property
    def date_text(self) -> str:
        try:
            return datetime.fromtimestamp(self.modified).strftime("%d.%m.%Y   %H:%M")
        except (ValueError, OSError, OverflowError):
            return "Дата неизвестна"


def _files(directory: Path):
    try:
        entries = os.scandir(directory)
    except FileNotFoundError:
        return
    with entries:
        for entry in entries:
            name = entry.name.lower()
            if not name.endswith(".mp4") or name.endswith((".video.mp4", ".part.mp4")) or name.startswith("."):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_size:
                yield Video(Path(entry.path), info.st_mtime, info.st_size)


def list_videos(directory: Path, limit: int) -> list[Video]:
    return heapq.nlargest(limit, _files(directory), key=lambda video: (video.modified, video.path.name))


def validate_video(path: Path, directory: Path) -> Path:
    if (
        path.parent != directory or path.suffix.lower() != ".mp4"
        or path.is_symlink() or not path.is_file() or not path.stat().st_size
    ):
        raise FileNotFoundError("Файл недоступен. Обновите список записей.")
    return path
