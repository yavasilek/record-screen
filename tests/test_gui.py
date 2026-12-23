import os
import sys
import threading
import time
from pathlib import Path

import pytest

from screen_recorder import gui
from screen_recorder.gui import GuiState, RecorderGui, RecorderStatus, format_elapsed, format_region_summary
from screen_recorder.history import list_videos, validate_video
from screen_recorder.selection import Region
from screen_recorder.settings import AppSettings


def test_format_region_summary_shows_dimensions_and_origin():
    assert format_region_summary(Region(-10, 20, 640, 360)) == "640 × 360 пикс.    ·    X -10    Y 20"


def test_elapsed():
    assert format_elapsed(-1) == "00:00:00"
    assert format_elapsed(3661) == "01:01:01"


def test_history_only_lists_completed_files_newest_first(tmp_path):
    assert list_videos(tmp_path / "missing", 5) == []
    (tmp_path / "directory.mp4").mkdir()
    for index, name in enumerate(("old.mp4", "newer.mp4", "newest.MP4", "a.part.mp4", "b.video.mp4", ".x.mp4")):
        path = tmp_path / name
        path.write_bytes(b"test")
        os.utime(path, (index + 10, index + 10))
    (tmp_path / "empty.mp4").touch()
    files = list_videos(tmp_path, 2)
    assert [file.path.name for file in files] == ["newest.MP4", "newer.mp4"]
    assert validate_video(files[0].path, tmp_path) == files[0].path
    files[0].path.unlink()
    with pytest.raises(FileNotFoundError):
        validate_video(files[0].path, tmp_path)
    with pytest.raises(FileNotFoundError):
        validate_video(files[1].path, tmp_path.parent)


def test_busy_states_cannot_start_another_recording():
    assert [state for state in RecorderStatus if GuiState(status=state).idle] == [
        RecorderStatus.READY, RecorderStatus.ERROR
    ]


class FakeRecorder:
    has_error = False

    def __init__(self, path):
        self.calls = []
        self.finish = threading.Event()

    def start(self, region, path, options):
        self.calls.append(("start", region, options, threading.get_ident()))
        self.output = path
        return path

    def stop(self):
        self.calls.append(("stop", threading.get_ident()))
        self.finish.wait(3)
        self.output.write_bytes(b"test")
        return self.output


def wait_for(app, condition, timeout=10):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, app.state
        app.root.update()
        time.sleep(.01)


class FakeHotkey:
    def __init__(self, value, callback):
        self.value = value
        self.callback = callback
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture(scope="module")
def tk_session():
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        pytest.skip("Tk needs a graphical session")
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(tk_session, tmp_path, monkeypatch):
    import tkinter as tk

    monkeypatch.setattr(gui, "RECORDINGS_DIR", tmp_path)
    monkeypatch.setattr(gui, "build_output_path", lambda: tmp_path / "capture.mp4")
    monkeypatch.setattr(gui, "load_settings", lambda: AppSettings(microphone=False, fps=30))
    monkeypatch.setattr(gui, "save_settings", lambda _: None)
    monkeypatch.setattr(gui, "GlobalHotkey", FakeHotkey)
    window = RecorderGui(FakeRecorder, lambda: Region(-40, 0, 301, 201), root=tk.Toplevel(tk_session))
    window.root.geometry("+50+50")
    window._ready(Path("test"))
    window._tick()
    try:
        yield window
    finally:
        window.recorder.finish.set()
        if not window._destroyed:
            window.exit_app()
            wait_for(window, lambda: window._destroyed)
        tk_session.update()


def test_hotkey_records_off_ui_thread_and_finalizes_once(app):
    ui_thread = threading.get_ident()
    app.hotkey.callback()
    wait_for(app, lambda: app.state.status == RecorderStatus.RECORDING)
    assert app.root.state() == "iconic"
    assert app.recorder.fps == 30
    assert app.view.rate.instate(["disabled"])
    start = app.recorder.calls[0]
    assert start[1] == Region(-40, 0, 300, 200)
    assert not start[2].microphone and start[3] != ui_thread
    app.hotkey.callback()
    wait_for(app, lambda: app.state.status == RecorderStatus.FINALIZING)
    app.toggle_recording()
    app.stop_recording()
    app.recorder.finish.set()
    wait_for(app, lambda: app.state.idle and app._selected() is not None)
    assert len(app.recorder.calls) == 2
    assert app.recorder.calls[-1][1] != ui_thread
    assert app._selected().name == "capture.mp4"
    assert app.view.rate.instate(["readonly", "!disabled"])
    assert app.root.state() == "normal"


def test_cancel_and_preserve_area(app):
    app.region_selector = lambda: None
    app.toggle_recording()
    assert not app.recorder.calls and app.state.idle
    app.full_screen()
    prior = app.state.region
    assert prior.width > 0
    app.select_area()
    assert app.state.region == prior


def test_failed_start_is_visible_and_retryable(app):
    def failed(*args, **kwargs):
        raise RuntimeError("Сбой устройства")
    app.recorder.start = failed
    app.toggle_recording()
    wait_for(app, lambda: app.state.status == RecorderStatus.ERROR)
    assert app.view.start.instate(["!disabled"])
    assert app.root.state() == "normal"
    assert "Сбой устройства" in app._details


def test_closing_during_start_waits_for_save(app):
    app.toggle_recording()
    app.exit_app()
    assert not app._destroyed
    app.recorder.finish.set()
    wait_for(app, lambda: app._destroyed)
    assert app.recorder.output.read_bytes() == b"test"
    assert app.hotkey.closed


def test_settings_write_failure_keeps_old_shortcut(app, monkeypatch):
    original = app.hotkey
    def refuse(_):
        raise PermissionError()
    monkeypatch.setattr(gui, "save_settings", refuse)
    with pytest.raises(PermissionError):
        app._apply_settings("Ctrl + F5", "close")
    assert app.hotkey is original and not original.closed
    assert app.settings.hotkey == original.value


def test_layout_fits_minimum_size_and_settings_are_accessible(app):
    app.root.deiconify()
    width, height = app.root.minsize()
    app.root.geometry(f"{width}x{height}")
    app.root.update()
    v = app.view
    for widget in (v.start, v.rate, v.preferences, v.folder, v.open, v.area, *v.controls):
        assert widget.winfo_ismapped()
        assert widget.winfo_width() >= widget.winfo_reqwidth() - 1, widget
        assert widget.winfo_height() >= widget.winfo_reqheight() - 1, widget
    assert {app.settings.tray_behavior, "close", "minimize", "close_and_minimize"} == set(app.ui.TRAY_LABELS)
    app.open_settings()
    assert app.view.dialog.grab_current() is app.view.dialog
    app.toggle_recording()
    assert not app.recorder.calls
