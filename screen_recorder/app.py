from __future__ import annotations

import argparse
import queue
import subprocess
import sys
import threading

from .ffmpeg_manager import ensure_ffmpeg
from .hotkey import GlobalHotkey
from .recorder import RecordingOptions, ScreenRecorder, build_output_path
from .selection import select_region
from .settings import load_settings
from .windows import enable_dpi_awareness, minimize_console, restore_console
from .gui import RecorderGui


class RecorderApp:
    def __init__(self) -> None:
        self.actions: queue.Queue[str] = queue.Queue(maxsize=1)
        self.stop_event = threading.Event()
        self.recorder: ScreenRecorder | None = None
        self.settings = load_settings()
        self._busy = threading.Event()

    def _on_hotkey(self) -> None:
        if not self._busy.is_set():
            try:
                self.actions.put_nowait("toggle")
            except queue.Full:
                pass

    def run(self) -> int:
        settings = self.settings
        ffmpeg_path = ensure_ffmpeg()
        self.recorder = ScreenRecorder(ffmpeg_path, fps=settings.fps)

        shortcut = GlobalHotkey(settings.hotkey, self._on_hotkey)
        print("Запись экрана запущена.")
        print(f"Горячая клавиша: {settings.hotkey}")
        print("Первое нажатие выбирает область и запускает запись, второе останавливает её.")
        print("Для выхода нажмите Ctrl+C в этом окне.")

        try:
            while not self.stop_event.is_set():
                self._handle_next_action()
                self._report_ffmpeg_exit()
        except KeyboardInterrupt:
            print("\nВыход...")
        finally:
            shortcut.close()
            self._stop_recording()
        return 0

    def _handle_next_action(self) -> None:
        try:
            action = self.actions.get(timeout=0.2)
        except queue.Empty:
            return

        if action == "toggle":
            self._busy.set()
            try:
                self._toggle_recording()
            except Exception as error:
                print(f"Ошибка записи: {error}")
            finally:
                self._busy.clear()

    def _toggle_recording(self) -> None:
        if self.recorder is None:
            return

        if self.recorder.is_recording or self.recorder.has_error:
            self._stop_recording()
            return

        print("Выберите область мышью. Esc отменяет выбор.")
        minimize_console()
        try:
            region = select_region()
        except BaseException:
            restore_console()
            raise
        if region is None:
            restore_console()
            print("Выбор отменён.")
            return

        output_path = build_output_path()
        try:
            self.recorder.start(region, output_path, options=RecordingOptions(
                system_audio=self.settings.system_audio,
                microphone=self.settings.microphone,
                show_cursor=self.settings.show_cursor,
            ))
        except BaseException:
            restore_console()
            raise
        print(f"Запись началась: {output_path}")

    def _stop_recording(self) -> None:
        if self.recorder is None:
            return

        try:
            output_path = self.recorder.stop()
        finally:
            restore_console()
        if output_path is not None:
            print(f"Запись остановлена: {output_path}")

    def _report_ffmpeg_exit(self) -> None:
        if self.recorder is None:
            return

        error = self.recorder.poll_error()
        if error is None:
            return

        restore_console()
        print("Запись прервана:")
        print(error)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="record-screen",
        description="Запись выбранной области экрана с системным звуком и микрофоном.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--console",
        action="store_true",
        help="Запустить консольный режим с горячей клавишей вместо GUI.",
    )
    mode.add_argument(
        "--self-test", action="store_true",
        help="Проверить компоненты приложения без захвата экрана и звука.",
    )
    return parser.parse_args(argv)


def self_test() -> int:
    """Exercise the actual packaged GUI, native extensions and codecs offline."""
    try:
        import numpy
        import pystray
        import soundcard
        from .audio import float_block_to_pcm16

        if not (pystray.Icon and soundcard.default_speaker and float_block_to_pcm16(numpy.zeros((1, 2)))):
            return 1
        window = RecorderGui()
        try:
            window.root.update_idletasks()
        finally:
            window.exit_app()
        subprocess.run(
            [
                str(ensure_ffmpeg()), "-nostdin", "-v", "error",
                "-f", "lavfi", "-i", "color=size=64x64:duration=0.1",
                "-f", "lavfi", "-i", "anullsrc=d=0.1", "-c:v", "libx264",
                "-c:a", "aac", "-f", "null", "-",
            ],
            check=True, timeout=60, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        if sys.stderr is not None:
            print(f"Проверка приложения не пройдена. {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    enable_dpi_awareness()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.self_test:
        return self_test()
    if args.console:
        return RecorderApp().run()
    return RecorderGui().run()


if __name__ == "__main__":
    raise SystemExit(main())
