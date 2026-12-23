from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from .config import BUNDLE_ROOT, PROJECT_ROOT

# Gyan Essentials: pin both the distribution and the extracted executable.
# https://github.com/GyanD/codexffmpeg/releases/tag/9.1
FFMPEG_BUILD = "ffmpeg-9.1-essentials_build"
FFMPEG_URL = f"https://github.com/GyanD/codexffmpeg/releases/download/9.1/{FFMPEG_BUILD}.zip"
ARCHIVE_SIZE = 119_467_219
ARCHIVE_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
BINARY_SHA256 = "ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07"
LICENSE_SHA256 = "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"


def _verify(path: Path, expected: str) -> None:
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise RuntimeError(f"Проверка SHA-256 не пройдена для {path.name}. Переустановите FFmpeg.")


def _checked_path(root: Path, relative: Path) -> Path:
    path = root.resolve() / relative
    if path.resolve() != path:
        raise RuntimeError(f"Каталог FFmpeg содержит перенаправление: {path}")
    return path


def ensure_ffmpeg(
    project_root: Path = PROJECT_ROOT,
    bundle_root: Path | None = BUNDLE_ROOT,
) -> Path:
    # A portable release must work offline and never search beside RecordScreen.exe.
    if bundle_root is None and getattr(sys, "frozen", False):
        raise RuntimeError("Отсутствует каталог встроенного FFmpeg. Переустановите RecordScreen.")
    if bundle_root is not None:
        binary = _checked_path(bundle_root, Path("tools/ffmpeg/bin/ffmpeg.exe"))
        if not binary.is_file():
            raise RuntimeError("Встроенный FFmpeg отсутствует. Переустановите RecordScreen.")
        _verify(binary, BINARY_SHA256)
        return binary

    base = Path("tools/ffmpeg") / FFMPEG_BUILD
    binary = _checked_path(project_root, base / "bin/ffmpeg.exe")
    license_file = _checked_path(project_root, base / "LICENSE")
    if binary.is_file() and license_file.is_file():
        _verify(binary, BINARY_SHA256)
        _verify(license_file, LICENSE_SHA256)
        return binary

    binary.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=binary.parent.parent) as staging:
        archive_path = Path(staging) / "ffmpeg.zip"
        _download_archive(archive_path)
        _install_archive(archive_path, binary, license_file)
    return binary


def _download_archive(destination: Path) -> None:
    from urllib.request import urlopen

    with urlopen(FFMPEG_URL, timeout=30) as response, destination.open("xb") as stream:
        remaining = ARCHIVE_SIZE
        while chunk := response.read(min(1 << 20, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise RuntimeError("Архив FFmpeg больше ожидаемого размера.")
            stream.write(chunk)
        if remaining:
            raise RuntimeError("Архив FFmpeg загружен не полностью.")


def _install_archive(archive_path: Path, binary: Path, license_file: Path) -> None:
    _verify(archive_path, ARCHIVE_SHA256)
    # Use only known members and destination names, never paths supplied by a ZIP.
    staged_binary = archive_path.parent / "ffmpeg.exe"
    staged_license = archive_path.parent / "LICENSE"
    with zipfile.ZipFile(archive_path) as archive:
        for member, target, digest in (
            ("bin/ffmpeg.exe", staged_binary, BINARY_SHA256),
            ("LICENSE", staged_license, LICENSE_SHA256),
        ):
            with archive.open(f"{FFMPEG_BUILD}/{member}") as source, target.open("xb") as stream:
                shutil.copyfileobj(source, stream, length=1 << 20)
            _verify(target, digest)
    staged_license.replace(license_file)
    staged_binary.replace(binary)
