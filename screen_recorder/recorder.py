from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .audio import AudioCapture, AudioCapturePaths
from .config import DEFAULT_FPS, RECORDINGS_DIR
from .selection import Region

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_START_TIMEOUT = 30.0
_FFMPEG_FLAGS = ("-n", "-hide_banner", "-nostats", "-loglevel", "error", "-xerror", "-abort_on", "empty_output")


@dataclass(frozen=True)
class RecordingOptions:
    show_cursor: bool = True
    system_audio: bool = True
    microphone: bool = True


def build_output_path(recordings_dir: Path = RECORDINGS_DIR) -> Path:
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    return recordings_dir / f"screen_{stamp}.mp4"


def h264_safe_region(region: Region) -> Region:
    width = region.width - (region.width % 2)
    height = region.height - (region.height % 2)
    if width < 2 or height < 2:
        raise ValueError("Слишком маленькая область записи.")
    return Region(x=region.x, y=region.y, width=width, height=height)


def build_video_capture_command(
    ffmpeg_path: Path,
    region: Region,
    video_path: Path,
    fps: int = DEFAULT_FPS,
    show_cursor: bool = True,
) -> list[str]:
    safe_region = h264_safe_region(region)
    if fps <= 0:
        raise ValueError("Частота кадров должна быть положительной.")
    return [
        str(ffmpeg_path),
        *_FFMPEG_FLAGS,
        "-f",
        "gdigrab",
        # The input format and rate are known. Do not buffer megabytes of
        # frames from a small region to infer them before opening the output.
        "-probesize",
        "32",
        "-framerate",
        str(fps),
        "-draw_mouse",
        "1" if show_cursor else "0",
        "-offset_x",
        str(safe_region.x),
        "-offset_y",
        str(safe_region.y),
        "-video_size",
        f"{safe_region.width}x{safe_region.height}",
        "-i",
        "desktop",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(fps),
        # Recoverable fragments during capture, a regular MP4 on clean stop.
        "-g",
        str(2 * fps),
        "-movflags",
        "+hybrid_fragmented+frag_keyframe",
        str(video_path),
    ]


def build_mux_command(
    ffmpeg_path: Path,
    video_path: Path,
    system_audio_path: Path | None,
    microphone_audio_path: Path | None,
    output_path: Path,
) -> list[str]:
    audio_paths = [path for path in (system_audio_path, microphone_audio_path) if path is not None]
    command = [
        str(ffmpeg_path),
        *_FFMPEG_FLAGS,
        "-nostdin",
        "-protocol_whitelist",
        "file",
        "-i",
        str(video_path),
    ]
    for path in audio_paths:
        command.extend(["-protocol_whitelist", "file", "-i", str(path)])

    command.extend(["-map", "0:v"])
    if len(audio_paths) == 2:
        command.extend([
            "-filter_complex",
            "[1:a][2:a]amix=inputs=2:duration=longest:dropout_transition=0,apad[a]",
            "-map",
            "[a]",
        ])
    elif len(audio_paths) == 1:
        command.extend(["-map", "1:a", "-af", "apad"])

    command.extend(["-c:v", "copy"])
    if audio_paths:
        command.extend(["-c:a", "aac", "-b:a", "192k", "-shortest"])
    command.extend(["-movflags", "+faststart", str(output_path)])
    return command


class ScreenRecorder:
    def __init__(
        self,
        ffmpeg_path: Path,
        fps: int = DEFAULT_FPS,
        audio_capture: AudioCapture | None = None,
    ) -> None:
        self.ffmpeg_path = ffmpeg_path
        self.fps = fps
        self.audio_capture = audio_capture or AudioCapture()
        self.process: subprocess.Popen[str] | None = None
        self.output_path: Path | None = None
        self.video_path: Path | None = None
        self.audio_paths: AudioCapturePaths | None = None
        self.log_path: Path | None = None

    @property
    def is_recording(self) -> bool:
        return self.process is not None and self.process.poll() is None

    @property
    def has_error(self) -> bool:
        """Cheap enough for the UI thread. Finalize via poll_error on a worker."""
        return self.process is not None and (
            self.process.poll() is not None
            or (self.audio_paths is not None and self.audio_capture.poll_error() is not None)
        )

    def start(
        self,
        region: Region,
        output_path: Path,
        options: RecordingOptions | None = None,
    ) -> Path:
        if self.process is not None:
            raise RuntimeError("Предыдущая запись ещё не завершена.")
        if os.path.lexists(output_path):
            raise FileExistsError(f"Файл уже существует: {output_path}")

        options = options or RecordingOptions()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        # An unguessable per-session directory keeps partial files out of the
        # gallery and on the same filesystem for atomic publication.
        work_dir = Path(tempfile.mkdtemp(prefix=".capture-", dir=output_path.parent)).absolute()
        self.output_path = output_path
        self.video_path = work_dir / "capture.mp4"
        self.log_path = work_dir / "ffmpeg.log"
        self.audio_paths = None
        try:
            command = build_video_capture_command(
                self.ffmpeg_path, region, self.video_path, fps=self.fps, show_cursor=options.show_cursor
            )
            video_ready = threading.Event()
            if options.system_audio or options.microphone:
                self.audio_paths = self.audio_capture.start(
                    self.video_path, system_audio=options.system_audio, microphone=options.microphone,
                    video_ready=video_ready,
                )
            with self.log_path.open("xb") as log:
                self.process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=log,
                    text=True,
                    creationflags=_NO_WINDOW,
                )
            # Popen only confirms the process exists. With a slow launch the
            # recorder can otherwise show several seconds before the first frame.
            deadline = time.monotonic() + _START_TIMEOUT
            while not self.video_path.is_file():
                if self.process.poll() is not None:
                    raise RuntimeError(f"Не удалось начать захват экрана.\n{_tail(self.log_path)}")
                if time.monotonic() >= deadline:
                    raise RuntimeError("FFmpeg не начал захват за 30 секунд.")
                time.sleep(0.02)
            video_ready.set()
        except (Exception, KeyboardInterrupt):
            if self.process is not None:
                if self.process.stdin is not None:
                    with suppress(OSError):
                        self.process.stdin.close()
                if self.process.poll() is None:
                    with suppress(OSError, subprocess.TimeoutExpired):
                        self.process.kill()
                        self.process.wait(timeout=3)
                if self.process.poll() is not None:
                    self.process = None
            if self.audio_paths is not None:
                with suppress(Exception):
                    self.audio_capture.stop()
            if self.process is None and not _has_data(self.video_path):
                _clean_session(work_dir)
            raise
        return output_path

    def stop(self, timeout: float = 8.0) -> Path | None:
        process = self.process
        if process is None:
            return None

        assert self.video_path and self.log_path and self.output_path
        work_dir = self.video_path.parent
        try:
            unexpected = process.poll() is not None
            if process.stdin is not None:
                with suppress(OSError):
                    if not unexpected:
                        process.stdin.write("q\n")
                with suppress(OSError):
                    process.stdin.close()

            audio_error = None
            if self.audio_paths is not None:
                try:
                    audio_error = self.audio_capture.poll_error()
                    self.audio_paths = self.audio_capture.stop()
                except Exception as exc:
                    audio_error = str(exc) or "Сбой записи звука."

            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.wait(timeout=3)
                raise RuntimeError("FFmpeg не ответил на команду остановки.") from exc
            if unexpected or code or not _has_data(self.video_path):
                raise RuntimeError(f"Запись видео прервана (FFmpeg, код {code}).\n{_tail(self.log_path)}")

            if audio_error:
                _publish(self.video_path, self.output_path)
                raise RuntimeError(f"Видео сохранено без звука: {self.output_path}\n{audio_error}")

            ready = self.video_path
            if self.audio_paths is not None:
                ready = work_dir / "combined.mp4"
                self._mux_recording(self.video_path, self.audio_paths, ready)
            _publish(ready, self.output_path)
        except Exception as exc:
            raise RuntimeError(f"{exc}\nПапка для восстановления: {work_dir}") from exc
        finally:
            if process.poll() is not None:
                self.process = None

        _clean_session(work_dir)
        return self.output_path

    def poll_error(self) -> str | None:
        if self.has_error:
            try:
                self.stop()
            except Exception as exc:
                return str(exc)
        return None

    def _mux_recording(self, video_path: Path, audio_paths: AudioCapturePaths, output_path: Path) -> None:
        command = build_mux_command(
            self.ffmpeg_path, video_path, audio_paths.system, audio_paths.microphone, output_path
        )
        # Allow longer recordings more time, without waiting forever on a stuck encoder.
        total_bytes = sum(p.stat().st_size for p in (video_path, audio_paths.system, audio_paths.microphone) if p)
        assert self.log_path
        with self.log_path.open("ab") as log:
            try:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=log,
                    creationflags=_NO_WINDOW,
                    timeout=60 + total_bytes / (10 * 1024**2),
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Превышено время объединения видео и звука.") from exc
        if completed.returncode or not _has_data(output_path):
            raise RuntimeError(f"Не удалось объединить видео и звук.\n{_tail(self.log_path)}")


def _has_data(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _publish(source: Path, destination: Path) -> None:
    # Do not use replace(): another instance may have saved this name since start().
    if os.name == "nt":
        source.rename(destination)
    else:
        os.link(source, destination)


def _clean_session(work_dir: Path) -> None:
    # Never delete a path supplied by a device or recursively remove unrelated files.
    for name in ("capture.mp4", "capture.system.wav", "capture.microphone.wav", "combined.mp4", "ffmpeg.log"):
        with suppress(OSError):
            (work_dir / name).unlink(missing_ok=True)
    with suppress(OSError):
        work_dir.rmdir()


def _tail(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 4096))
            return stream.read(4096).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""
