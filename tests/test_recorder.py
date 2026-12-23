import io
import subprocess
from pathlib import Path

import pytest

from screen_recorder.audio import AudioCapturePaths
from screen_recorder.recorder import (
    RecordingOptions,
    ScreenRecorder,
    build_mux_command,
    build_video_capture_command,
)
from screen_recorder.selection import Region


def test_build_video_capture_command_records_desktop_region_without_audio():
    command = build_video_capture_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        region=Region(x=10, y=20, width=640, height=360),
        video_path=Path("recordings/out.video.mp4"),
        fps=20,
    )

    assert command[:2] == [str(Path("tools/ffmpeg/bin/ffmpeg.exe")), "-n"]
    assert "-nostats" in command
    assert "hybrid_fragmented" in command[command.index("-movflags") + 1]
    assert "gdigrab" in command
    assert "-offset_x" in command
    assert command[command.index("-offset_x") + 1] == "10"
    assert command[command.index("-offset_y") + 1] == "20"
    assert command[command.index("-video_size") + 1] == "640x360"
    assert "wasapi" not in command
    assert command[-1] == str(Path("recordings/out.video.mp4"))


def test_build_video_capture_command_trims_odd_dimensions_for_h264():
    command = build_video_capture_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        region=Region(x=11, y=8, width=1891, height=1213),
        video_path=Path("recordings/out.video.mp4"),
        fps=20,
    )

    assert command[command.index("-video_size") + 1] == "1890x1212"


def test_build_video_capture_command_can_hide_cursor():
    command = build_video_capture_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        region=Region(x=0, y=0, width=640, height=360),
        video_path=Path("recordings/out.video.mp4"),
        fps=20,
        show_cursor=False,
    )

    assert command[command.index("-draw_mouse") + 1] == "0"


def test_build_mux_command_mixes_system_and_microphone_audio():
    command = build_mux_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        video_path=Path("recordings/out.video.mp4"),
        system_audio_path=Path("recordings/out.system.wav"),
        microphone_audio_path=Path("recordings/out.microphone.wav"),
        output_path=Path("recordings/out.mp4"),
    )

    assert command[:2] == [str(Path("tools/ffmpeg/bin/ffmpeg.exe")), "-n"]
    assert "-nostdin" in command
    assert command.count("-i") == 3
    assert str(Path("recordings/out.video.mp4")) in command
    assert str(Path("recordings/out.system.wav")) in command
    assert str(Path("recordings/out.microphone.wav")) in command
    assert any("amix=inputs=2:duration=longest:dropout_transition=0" in part for part in command)
    assert ",apad[a]" in command[command.index("-filter_complex") + 1]
    assert "-shortest" in command
    assert command[-1] == str(Path("recordings/out.mp4"))


def test_build_mux_command_supports_system_audio_only():
    command = build_mux_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        video_path=Path("recordings/out.video.mp4"),
        system_audio_path=Path("recordings/out.system.wav"),
        microphone_audio_path=None,
        output_path=Path("recordings/out.mp4"),
    )

    assert command.count("-i") == 2
    assert str(Path("recordings/out.system.wav")) in command
    assert "-filter_complex" not in command
    assert command[command.index("-af") + 1] == "apad"
    assert "-shortest" in command
    assert command[-1] == str(Path("recordings/out.mp4"))


def test_build_mux_command_supports_video_only_output():
    command = build_mux_command(
        ffmpeg_path=Path("tools/ffmpeg/bin/ffmpeg.exe"),
        video_path=Path("recordings/out.video.mp4"),
        system_audio_path=None,
        microphone_audio_path=None,
        output_path=Path("recordings/out.mp4"),
    )

    assert command.count("-i") == 1
    assert "-filter_complex" not in command
    assert "-c:a" not in command
    assert command[-1] == str(Path("recordings/out.mp4"))


REGION = Region(-200, 0, 100, 120)
SILENT = RecordingOptions(system_audio=False, microphone=False)


class FakeAudio:
    def __init__(self):
        self.error = None
        self.paths = None
        self.stopped = False

    def start(self, output, *, system_audio, microphone, video_ready):
        assert not video_ready.is_set()
        self.video_ready = video_ready
        self.paths = AudioCapturePaths(
            output.with_suffix(".system.wav") if system_audio else None,
            output.with_suffix(".microphone.wav") if microphone else None,
        )
        for path in (self.paths.system, self.paths.microphone):
            if path:
                path.write_bytes(b"audio")
        return self.paths

    def poll_error(self):
        return self.error

    def stop(self):
        self.stopped = True
        if self.error:
            raise RuntimeError(self.error)
        return self.paths


class FakeProcess:
    def __init__(self, command, **kwargs):
        self.stdin = io.StringIO()
        self.returncode = None
        self.hung = False
        Path(command[-1]).write_bytes(b"video")

    def poll(self):
        return self.returncode

    def wait(self, timeout):
        if self.hung and self.returncode is None:
            raise subprocess.TimeoutExpired("ffmpeg", timeout)
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def kill(self):
        self.returncode = -1


@pytest.fixture
def recorder(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    return ScreenRecorder(Path("ffmpeg.exe"), audio_capture=FakeAudio())


def test_no_audio_skips_devices_and_mux_and_preserves_unrelated_files(recorder, tmp_path):
    output = tmp_path / "out.mp4"
    existing = tmp_path / "out.video.mp4"
    existing.write_bytes(b"previous")
    recorder.start(REGION, output, SILENT)
    assert not output.exists()
    assert recorder.is_recording and not recorder.has_error
    assert recorder.stop() == output
    assert recorder.stop() is None
    assert recorder.audio_capture.paths is None
    assert output.read_bytes() == b"video"
    assert existing.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {existing, output}


def test_existing_output_is_never_overwritten_even_during_recording(recorder, tmp_path):
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output, SILENT)
    output.write_bytes(b"existing")
    with pytest.raises(RuntimeError, match="восстановления"):
        recorder.stop()
    with pytest.raises(FileExistsError):
        recorder.start(REGION, output, SILENT)
    assert output.read_bytes() == b"existing"
    assert recorder.video_path.read_bytes() == b"video"


def test_startup_failure_releases_audio_and_private_files(recorder, tmp_path, monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError("ffmpeg")

    monkeypatch.setattr(subprocess, "Popen", missing)
    with pytest.raises(FileNotFoundError):
        recorder.start(REGION, tmp_path / "out.mp4")
    assert recorder.audio_capture.stopped
    assert not list(tmp_path.iterdir())


def test_successful_mux_removes_only_session_files(recorder, tmp_path, monkeypatch):
    def mux(command, **kwargs):
        assert kwargs["timeout"] >= 60
        Path(command[-1]).write_bytes(b"complete")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", mux)
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output)
    assert recorder.audio_capture.video_ready.is_set()
    assert recorder.stop() == output
    assert output.read_bytes() == b"complete"
    assert list(tmp_path.iterdir()) == [output]


@pytest.mark.parametrize("exit_code", [1, None])
def test_start_rejects_exit_or_timeout_before_output_is_opened(recorder, tmp_path, monkeypatch, exit_code):
    def stalled(command, **kwargs):
        process = FakeProcess(command, **kwargs)
        Path(command[-1]).unlink()
        process.returncode = exit_code
        return process

    monkeypatch.setattr(subprocess, "Popen", stalled)
    monkeypatch.setattr("screen_recorder.recorder._START_TIMEOUT", 0)
    with pytest.raises(RuntimeError, match="захват"):
        recorder.start(REGION, tmp_path / "out.mp4")
    assert recorder.process is None
    assert recorder.audio_capture.stopped
    assert not recorder.audio_capture.video_ready.is_set()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["timeout", "nonzero", "empty"])
def test_failed_mux_keeps_originals_and_does_not_publish(recorder, tmp_path, monkeypatch, failure):
    def mux(command, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        Path(command[-1]).write_bytes(b"" if failure == "empty" else b"partial")
        return subprocess.CompletedProcess(command, int(failure == "nonzero"))

    monkeypatch.setattr(subprocess, "run", mux)
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output)
    with pytest.raises(RuntimeError, match="восстановления"):
        recorder.stop()
    assert not output.exists()
    assert recorder.video_path.read_bytes() == b"video"
    assert recorder.audio_paths.system.read_bytes() == b"audio"
    assert recorder.audio_paths.microphone.read_bytes() == b"audio"


def test_audio_failure_reports_video_saved_without_sound(recorder, tmp_path):
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output)
    recorder.audio_capture.error = "lost microphone"
    assert recorder.has_error
    error = recorder.poll_error()
    assert "без звука" in error and "lost microphone" in error
    assert recorder.audio_capture.stopped
    assert output.read_bytes() == b"video"
    assert not recorder.has_error


def test_early_exit_retains_video_and_reports_only_log_tail(recorder, tmp_path):
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output)
    recorder.process.returncode = 1
    recorder.log_path.write_bytes(b"old" * 10000 + b"last error")
    with pytest.raises(RuntimeError, match="Предыдущая"):
        recorder.start(REGION, output)
    error = recorder.poll_error()
    assert "last error" in error and len(error) < 5000
    assert recorder.audio_capture.stopped
    assert recorder.video_path.exists() and not output.exists()
    assert recorder.poll_error() is None


def test_hung_capture_is_killed_and_not_mistaken_for_success(recorder, tmp_path):
    output = tmp_path / "out.mp4"
    recorder.start(REGION, output)
    process = recorder.process
    process.hung = True
    with pytest.raises(RuntimeError, match="не ответил"):
        recorder.stop(timeout=0.01)
    assert process.stdin.closed and process.returncode == -1
    assert recorder.audio_capture.stopped and not output.exists()
    assert recorder.video_path.exists()
