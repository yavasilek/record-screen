from __future__ import annotations

import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

import pytest

from screen_recorder import ffmpeg_manager as manager


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def distribution(monkeypatch):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{manager.FFMPEG_BUILD}/bin/ffmpeg.exe", b"ffmpeg")
        archive.writestr(f"{manager.FFMPEG_BUILD}/LICENSE", b"license")
        archive.writestr(f"{manager.FFMPEG_BUILD}/bin/ffplay.exe", b"unneeded")
        archive.writestr("extra.txt", b"unneeded")
    data = buffer.getvalue()
    monkeypatch.setattr(manager, "ARCHIVE_SIZE", len(data))
    monkeypatch.setattr(manager, "ARCHIVE_SHA256", _sha256(data))
    monkeypatch.setattr(manager, "BINARY_SHA256", _sha256(b"ffmpeg"))
    monkeypatch.setattr(manager, "LICENSE_SHA256", _sha256(b"license"))
    return data


def _offline(*args, **kwargs):
    pytest.fail("Unexpected network request")


def test_source_installs_only_expected_files_and_reuses_verified_copy(tmp_path, monkeypatch, distribution):
    def download(url, *, timeout):
        assert url == manager.FFMPEG_URL
        assert timeout > 0
        return io.BytesIO(distribution)

    monkeypatch.setattr(urllib.request, "urlopen", download)
    binary = manager.ensure_ffmpeg(tmp_path)
    assert binary == tmp_path / "tools" / "ffmpeg" / manager.FFMPEG_BUILD / "bin" / "ffmpeg.exe"
    assert binary.read_bytes() == b"ffmpeg"
    license_file = binary.parent.parent / "LICENSE"
    assert license_file.read_bytes() == b"license"
    assert {p for p in tmp_path.rglob("*") if p.is_file()} == {binary, license_file}
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    assert manager.ensure_ffmpeg(tmp_path) == binary
    binary.write_bytes(b"damaged")
    with pytest.raises(RuntimeError, match="SHA-256"):
        manager.ensure_ffmpeg(tmp_path)


@pytest.mark.parametrize("response", ["short", "long", "wrong_digest", "wrong_binary"])
def test_invalid_download_never_publishes_files(tmp_path, monkeypatch, distribution, response):
    data = distribution
    if response == "short":
        data = data[:-1]
    elif response == "long":
        data += b"x"
    elif response == "wrong_digest":
        monkeypatch.setattr(manager, "ARCHIVE_SHA256", "wrong")
    else:
        monkeypatch.setattr(manager, "BINARY_SHA256", "wrong")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: io.BytesIO(data))
    with pytest.raises(RuntimeError):
        manager.ensure_ffmpeg(tmp_path)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_bundle_never_uses_local_binary_or_downloads(tmp_path, monkeypatch, distribution):
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(RuntimeError, match="Переустановите"):
        manager.ensure_ffmpeg(tmp_path, None)
    bundle = tmp_path / "_MEI12345"
    relative = Path("tools/ffmpeg/bin/ffmpeg.exe")
    local = tmp_path / relative
    local.parent.mkdir(parents=True)
    local.write_bytes(b"other")
    with pytest.raises(RuntimeError, match="отсутствует"):
        manager.ensure_ffmpeg(tmp_path, bundle)
    bundled = bundle / relative
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"ffmpeg")
    assert manager.ensure_ffmpeg(tmp_path, bundle) == bundled
    bundled.write_bytes(b"invalid")
    with pytest.raises(RuntimeError, match="SHA-256"):
        manager.ensure_ffmpeg(tmp_path, bundle)


def test_redirected_tools_directory_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    external = tmp_path / "other"
    external.mkdir()
    tools = tmp_path / "tools"
    if sys.platform == "win32":
        # Directory junctions work without the Windows symlink privilege.
        import _winapi

        _winapi.CreateJunction(str(external), str(tools))
    else:
        tools.symlink_to(external, target_is_directory=True)
    with pytest.raises(RuntimeError, match="перенаправление"):
        manager.ensure_ffmpeg(tmp_path)
    assert not list(external.iterdir())
