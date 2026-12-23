from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="requires cmd.exe")
def test_launcher_help_hides_pip_satisfied_output():
    project_root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        ["cmd", "/c", "RecordScreen.bat", "--help"],
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    output = completed.stdout + completed.stderr

    assert completed.returncode == 0, output
    assert "usage: record-screen" in output
    assert "Запись выбранной области" in output
    assert "Requirement already satisfied" not in output
    assert "Checking dependencies" not in output
    assert "Creating local Python environment" not in output


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows PowerShell")
def test_first_run_uses_first_python_on_path(tmp_path):
    root = Path(__file__).resolve().parents[1]
    shutil.copyfile(root / "RecordScreen.ps1", tmp_path / "RecordScreen.ps1")
    app = tmp_path / "screen_recorder"
    app.mkdir()
    (app / "app.py").write_text("import sys; print(sys.executable)", encoding="utf-8")
    other = tmp_path / "alternate interpreter"
    other.mkdir()
    (other / "python.exe").touch()
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), str(other), env["PATH"]])
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "RecordScreen.ps1", "--help"],
        cwd=tmp_path, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()).samefile(sys.executable)
    assert not (tmp_path / ".venv").exists()


def test_launcher_uses_pythonw_for_normal_gui_startup():
    project_root = Path(__file__).resolve().parents[1]
    launcher = (project_root / "RecordScreen.ps1").read_text(encoding="utf-8")

    assert "pythonw.exe" in launcher
    assert "$AppArgs.Count -eq 0" in launcher
    assert "Get-FileHash" in launcher
    assert "LastWriteTimeUtc" in launcher
    assert "codex-runtimes" not in launcher
