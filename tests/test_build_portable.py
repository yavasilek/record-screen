import subprocess
import sys
from pathlib import Path

import pytest


BUILD_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_portable.ps1"


def test_build_script_creates_versioned_onefile_release_with_bundled_ffmpeg():
    script = BUILD_SCRIPT.read_text(encoding="utf-8")

    assert "RecordScreen-v$Version" in script
    assert "PyInstaller" in script
    assert "requirements-dev.txt" in script
    assert "record_screen_gui.py" in script
    assert "--onefile" in script
    assert script.index("--self-test") < script.index("Compress-Archive")
    assert "--add-binary $FfmpegBinary" in script
    assert 'Join-Path $ReleaseRoot "RecordScreen.exe"' in script
    assert "Compress-Archive -LiteralPath $ExePath" in script
    assert "--icon $IconPath" in script
    assert "--noupx" in script
    assert "--collect-data soundcard" in script
    assert "--exclude-module PIL.ImageMath" in script
    assert "--exclude-module PIL._imagingmath" in script
    assert "ensure_ffmpeg()" in script
    assert "Get-ChildItem" not in script
    assert "Remove-Item" not in script


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows PowerShell")
def test_rebuild_only_replaces_named_outputs(tmp_path):
    script = BUILD_SCRIPT.read_text(encoding="utf-8")
    start = script.index("function Publish-PortableFile")
    publisher = script[start:script.index("\n}", start) + 2]
    (tmp_path / "new.exe").write_bytes(b"built")
    (tmp_path / "old.exe").write_bytes(b"old")
    (tmp_path / "recordings").mkdir()
    recording = tmp_path / "recordings" / "keep.mp4"
    recording.write_bytes(b"video")
    command = (
        f"$ErrorActionPreference = 'Stop'\n{publisher}\n"
        "Publish-PortableFile (Join-Path $PWD 'new.exe') (Join-Path $PWD 'old.exe')"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        check=True,
        timeout=120,
    )
    assert (tmp_path / "old.exe").read_bytes() == b"built"
    assert recording.read_bytes() == b"video"
