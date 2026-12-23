from __future__ import annotations

import os
import queue
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

from .config import RECORDINGS_DIR
from .ffmpeg_manager import ensure_ffmpeg
from .history import Video, list_videos, validate_video
from .hotkey import GlobalHotkey, parse_hotkey
from .recorder import RecordingOptions, ScreenRecorder, build_output_path, h264_safe_region
from .selection import Region, desktop_bounds, select_region
from .settings import (
    TRAY_BEHAVIOR_CLOSE,
    TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE,
    TRAY_BEHAVIOR_MINIMIZE,
    load_settings,
    save_settings,
)
from .tray import TrayController


class RecorderStatus(Enum):
    LOADING = "Подготовка"
    READY = "Готово к записи"
    SELECTING = "Выбор области"
    STARTING = "Запуск записи"
    RECORDING = "Идёт запись"
    FINALIZING = "Сохранение MP4"
    ERROR = "Ошибка"


@dataclass
class GuiState:
    status: RecorderStatus = RecorderStatus.LOADING
    region: Region | None = None
    started: float | None = None
    closing: bool = False
    stop_requested: bool = False

    @property
    def idle(self):
        return self.status in {RecorderStatus.READY, RecorderStatus.ERROR}


def format_elapsed(seconds: int) -> str:
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_region_summary(region: Region) -> str:
    return f"{region.width} × {region.height} пикс.    ·    X {region.x}    Y {region.y}"


def _history():
    videos = list_videos(RECORDINGS_DIR, 40)
    free = shutil.disk_usage(RECORDINGS_DIR if RECORDINGS_DIR.exists() else RECORDINGS_DIR.parent).free
    return videos, free


class RecorderGui:
    def __init__(self, recorder_factory=ScreenRecorder, region_selector=None, *, root=None) -> None:
        import tkinter as tk
        from . import view

        self.ui = view
        self.root = root if root is not None else tk.Tk()
        self.root.withdraw()
        self.settings = load_settings()
        self.state = GuiState()
        self.recorder_factory = recorder_factory
        self.region_selector = region_selector or (lambda: select_region(self.root))
        self.recorder: ScreenRecorder | None = None
        self.hotkey: GlobalHotkey | None = None
        self.files: list[Video] = []
        self._history_generation = 0
        self._details = ""
        self._elapsed = -1
        self._destroyed = False
        self._timers: set[str] = set()
        self._traying = False
        self._actions: queue.SimpleQueue[str] = queue.SimpleQueue()
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="record-screen")
        self.tray = TrayController(
            on_show=lambda: self._actions.put("show"),
            on_exit=lambda: self._actions.put("exit"),
            on_stop=lambda: self._actions.put("stop"),
            on_ready=lambda: self._actions.put("tray_ready"),
            on_failure=lambda: self._actions.put("tray_failed"),
        )
        self.view = view.RecorderView(self.root, self, self.settings)
        self.root.protocol("WM_DELETE_WINDOW", self.request_close)
        self.root.bind("<Unmap>", self._on_minimize, add="+")
        self.root.bind("<F5>", lambda _: self.refresh_recordings())
        self._status(RecorderStatus.LOADING, "Подготовка FFmpeg…")

    def run(self) -> int:
        self.root.deiconify()
        self.root.after_idle(self._initialize)
        self._tick()
        self.root.mainloop()
        return 0

    def _later(self, delay, callback):
        def run():
            self._timers.discard(handle)
            callback()

        handle = self.root.after(delay, run)
        self._timers.add(handle)

    def _background(self, work, success, failure):
        # Neither Tk nor widget variables may be touched by a worker thread.
        result = self._workers.submit(work)

        def check():
            if not result.done():
                self._later(50, check)
                return
            try:
                value = result.result()
            except Exception as error:
                failure(error)
            else:
                success(value)

        self._later(30, check)

    def _initialize(self):
        self._status(RecorderStatus.LOADING, "Подготовка FFmpeg…")
        self.refresh_recordings()
        self._background(ensure_ffmpeg, self._ready, self._failed)

    def _ready(self, path):
        self.recorder = self.recorder_factory(path)
        self._status(RecorderStatus.READY, "Выберите область или нажмите «Начать запись».")
        try:
            self.hotkey = self._register(self.settings.hotkey)
        except RuntimeError as error:
            self.view.shortcut.configure(text="Клавиша недоступна", fg=self.ui.AMBER)
            self._notice(f"{error} Доступно управление кнопками.", warning=True)

    def _register(self, value):
        return GlobalHotkey(value, lambda: self._actions.put("toggle"))

    def request_close(self):
        if self.settings.tray_behavior in {TRAY_BEHAVIOR_CLOSE, TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE}:
            self.hide_to_tray()
        else:
            self.exit_app()

    def exit_app(self):
        if self._destroyed:
            return
        self.state.closing = True
        if self.state.status == RecorderStatus.RECORDING:
            self.stop_recording()
        elif self.state.status not in {RecorderStatus.STARTING, RecorderStatus.FINALIZING, RecorderStatus.SELECTING}:
            self._destroyed = True
            self.tray.stop()
            if self.hotkey:
                self.hotkey.close()
            self._workers.shutdown(wait=False, cancel_futures=True)
            for handle in self._timers:
                self.root.after_cancel(handle)
            self._timers.clear()
            self.root.destroy()

    def hide_to_tray(self):
        if self._destroyed or self._traying or self.state.status == RecorderStatus.SELECTING:
            return
        try:
            self._traying = True
            self.tray.show(recording=self.state.status == RecorderStatus.RECORDING)
        except Exception as exc:
            self._restore()
            self._notice(f"Не удалось скрыть окно в трей. {exc}", warning=True)

    def _restore(self):
        self._traying = False
        self.tray.hide()
        self.root.deiconify()
        self.root.lift()

    def _on_minimize(self, event):
        if event.widget is self.root and self.root.state() == "iconic" and (
            self.settings.tray_behavior in {TRAY_BEHAVIOR_MINIMIZE, TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE}
        ):
            self.hide_to_tray()

    def toggle_recording(self):
        if self.view.dialog is not None or self.state.closing:
            return
        if self.state.status in {RecorderStatus.RECORDING, RecorderStatus.STARTING}:
            self.stop_recording()
        elif self.state.idle:
            if self.recorder is None:
                self._initialize()
            else:
                self.start_recording()

    def start_recording(self):
        if not self.state.idle or self.recorder is None:
            return
        if self.state.region is None:
            self.select_area(start=True)
            return
        region = self.state.region
        options = RecordingOptions(
            show_cursor=self.view.show_cursor.get(),
            system_audio=self.view.system_audio.get(),
            microphone=self.view.microphone.get(),
        )
        self.recorder.fps = self.view.fps.get()
        self.state.stop_requested = False
        self._status(RecorderStatus.STARTING, "Подготовка выбранных источников…")
        self._traying = False
        self.tray.hide()
        self.root.withdraw()
        recorder = self.recorder
        self._background(lambda: recorder.start(region, build_output_path(), options=options),
                         self._started, self._failed)

    def _started(self, _path):
        self.state.started = time.monotonic()
        self._elapsed = -1
        self._status(RecorderStatus.RECORDING, "Остановите запись кнопкой или горячей клавишей.")
        if self.state.closing or self.state.stop_requested:
            self.stop_recording()
            return
        # Keep a way to stop from the taskbar even if hotkey registration failed.
        if self.settings.tray_behavior in {TRAY_BEHAVIOR_MINIMIZE, TRAY_BEHAVIOR_CLOSE_AND_MINIMIZE}:
            self.hide_to_tray()
        else:
            self.root.iconify()

    def stop_recording(self):
        if self.state.status == RecorderStatus.STARTING:
            self.state.stop_requested = True
        elif self.state.status == RecorderStatus.RECORDING:
            self._finish()

    def _finish(self, interrupted=False):
        self._status(RecorderStatus.FINALIZING, "Сохраняю запись. Дождитесь завершения…")
        self.state.started = None
        recorder = self.recorder

        def finish():
            if interrupted:
                raise RuntimeError(recorder.poll_error() or "Запись прервалась.")
            return recorder.stop()

        self._background(finish, self._saved, self._failed)

    def _saved(self, path):
        if self.state.closing:
            self.state.status = RecorderStatus.READY
            self.exit_app()
            return
        self._restore()
        self._status(RecorderStatus.READY, f"Сохранено  ·  {path.name}")
        self.refresh_recordings(selected=path)

    def _failed(self, exc):
        self.state.closing = False
        self.state.started = None
        self._restore()
        self._status(RecorderStatus.ERROR, str(exc) or type(exc).__name__)
        self.refresh_recordings()

    def _region(self, region: Region):
        self.state.region = h264_safe_region(region)
        self.view.area.configure(text=format_region_summary(self.state.region))
        self._status(RecorderStatus.READY, "Область выбрана. При старте окно свернётся.")

    def full_screen(self):
        if self.state.idle:
            self._region(desktop_bounds(self.root, primary=True))

    def select_area(self, start=False):
        if not self.state.idle:
            return
        self._status(RecorderStatus.SELECTING, "Выберите область. Esc отменяет выбор.")
        self._traying = False
        self.tray.hide()
        self.root.withdraw()
        try:
            region = self.region_selector()
            if region is None:
                self._status(RecorderStatus.READY, "Выбор отменён.")
            else:
                self._region(region)
        except Exception as exc:
            self._failed(exc)
            return
        if self.state.closing:
            self.exit_app()
        elif region and start:
            self.start_recording()
        else:
            self._restore()

    def _status(self, status, message):
        self.state.status = status
        recording = status == RecorderStatus.RECORDING
        failed = status == RecorderStatus.ERROR
        color = self.ui.RED if failed or recording else self.ui.GREEN if self.state.idle else self.ui.AMBER
        self.view.status.configure(text=f"●   {status.value}", fg=color)
        for control in self.view.controls:
            self.ui.set_enabled(control, self.state.idle)
        self.ui.set_enabled(self.view.start, self.state.idle or recording)
        label = {
            RecorderStatus.LOADING: "Подготовка…",
            RecorderStatus.STARTING: "Запуск…",
            RecorderStatus.FINALIZING: "Сохранение…",
            RecorderStatus.RECORDING: "Остановить запись",
        }.get(status, "Повторить подготовку" if failed and not self.recorder else "Начать запись")
        self.view.start.configure(text=label, style="Stop.TButton" if recording else "Record.TButton")
        self._notice(message, warning=failed)

    def _notice(self, message, warning=False):
        self._details = message
        self.view.message.configure(text=message.partition("\n")[0], fg=self.ui.AMBER if warning else self.ui.MUTED)
        if warning:
            self.view.space.pack_forget()
            self.view.more.pack(side="right")
        else:
            self.view.more.pack_forget()
            self.view.space.pack(side="right")

    def show_details(self):
        from tkinter import messagebox
        messagebox.showwarning("Запись экрана", self._details, parent=self.root)

    def _tick(self):
        while not self._actions.empty():
            action = self._actions.get_nowait()
            if action == "toggle":
                self.toggle_recording()
            elif action == "stop":
                self.stop_recording()
            elif action == "exit":
                self.exit_app()
            elif action == "show":
                self._restore()
            elif action == "tray_ready" and self._traying:
                self.root.withdraw()
            elif action == "tray_failed" and self._traying:
                self._restore()
                self._notice("Трей недоступен. Окно восстановлено.", warning=True)
            if self._destroyed:
                return
        if self.state.status == RecorderStatus.RECORDING:
            if self.recorder.has_error:
                self._finish(interrupted=True)
            else:
                elapsed = int(time.monotonic() - self.state.started)
                if elapsed != self._elapsed:
                    self._elapsed = elapsed
                    self.view.timer.configure(text=format_elapsed(elapsed))
                    self.root.title(f"●  {format_elapsed(elapsed)}   Запись экрана")
        elif self._elapsed != -1:
            self._elapsed = -1
            self.root.title("Запись экрана")
            self.view.timer.configure(text=format_elapsed(0))
        self._later(100, self._tick)

    def open_settings(self):
        if self.state.idle and self.view.dialog is None:
            self.view.show_settings(self.settings, self._apply_settings)

    def _capture_settings(self):
        return replace(self.settings, fps=self.view.fps.get(), show_cursor=self.view.show_cursor.get(),
                       microphone=self.view.microphone.get(), system_audio=self.view.system_audio.get())

    def save_capture_options(self):
        if not self.state.idle:
            return
        updated = self._capture_settings()
        if updated == self.settings:
            return
        try:
            save_settings(updated)
            self.settings = updated
            self._notice("Параметры записи сохранены.")
        except OSError as error:
            self._notice(f"Настройки действуют до выхода. Не удалось записать файл.\n{error}", warning=True)

    def _apply_settings(self, hotkey, behavior):
        value = "+".join(part.strip().lower() for part in hotkey.split("+"))
        chord = parse_hotkey(value)
        previous = self.hotkey
        changed = previous is None or chord != parse_hotkey(self.settings.hotkey)
        candidate = self._register(value) if changed else previous
        updated = replace(self._capture_settings(), hotkey=value, tray_behavior=behavior)
        try:
            save_settings(updated)
        except Exception:
            if changed:
                candidate.close()
            raise
        if changed and previous:
            previous.close()
        self.hotkey = candidate
        self.settings = updated
        self.view.shortcut.configure(text=self.ui.shortcut_label(value), fg=self.ui.MUTED)
        self._notice("Настройки сохранены.")

    def refresh_recordings(self, selected=None):
        if selected is None:
            selected = self._selected()
        self._history_generation += 1
        generation = self._history_generation

        def show(result):
            if generation != self._history_generation:
                return
            self.files, free = result
            self.view.show_videos(self.files, selected)
            self.selection_changed()
            self.view.space.configure(text=f"Свободно  {free / 1024**3:.1f} ГБ",
                                      fg=self.ui.AMBER if free < 1024**3 else self.ui.MUTED)

        def failed(exc):
            if generation == self._history_generation and self.state.status != RecorderStatus.ERROR:
                self._notice(f"Нет доступа к папке записей.\n{exc}", warning=True)

        self._background(_history, show, failed)

    def _selected(self) -> Path | None:
        indices = self.view.videos.selection()
        if indices and int(indices[0]) < len(self.files):
            return self.files[int(indices[0])].path
        return None

    def selection_changed(self):
        path = self._selected()
        self.view.file_name.configure(text=path.name if path else "")
        self.view.folder.configure(text="Показать в папке" if path else "Папка записей")

    def open_selected(self):
        path = self._selected()
        if path:
            try:
                os.startfile(validate_video(path, RECORDINGS_DIR))
            except OSError as exc:
                self._notice(str(exc), warning=True)
                self.refresh_recordings()

    def open_folder(self):
        path = self._selected()
        try:
            if path:
                explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
                subprocess.Popen([str(explorer), "/select,", str(validate_video(path, RECORDINGS_DIR))])
            else:
                RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
                os.startfile(RECORDINGS_DIR)
        except OSError as exc:
            self._notice(str(exc), warning=True)
            self.refresh_recordings()
