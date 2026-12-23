import sys
import threading
import wave
from types import SimpleNamespace

import numpy as np
import pytest

import screen_recorder.audio as audio
from screen_recorder.audio import (
    AudioCapture,
    AudioCaptureError,
    AudioCapturePaths,
    MicrophoneAccessError,
    choose_loopback_microphone,
    float_block_to_pcm16,
    microphone_permission_help,
)


def test_microphone_permission_help_mentions_windows_settings():
    help_text = microphone_permission_help()

    assert "Параметры Windows" in help_text
    assert "Микрофон" in help_text
    assert "классических приложений" in help_text


def test_choose_loopback_microphone_prefers_default_speaker_name():
    headphones = SimpleNamespace(name="USB Headphones", isloopback=True)
    speaker = SimpleNamespace(name="Onboard Speaker", isloopback=True)
    microphone = SimpleNamespace(name="Onboard Microphone", isloopback=False)

    assert choose_loopback_microphone([microphone, headphones, speaker], "Onboard Speaker") is speaker


def test_loopback_matches_endpoint_id_and_never_records_another_device():
    a = SimpleNamespace(name="USB Audio", isloopback=True, id="a")
    b = SimpleNamespace(name="USB Audio", isloopback=True, id="b")
    assert choose_loopback_microphone([a, b], "USB Audio", "b") is b
    with pytest.raises(AudioCaptureError):
        choose_loopback_microphone([a], "USB Audio", "b")
    with pytest.raises(AudioCaptureError):
        choose_loopback_microphone([a], "HDMI")


def test_float_block_to_pcm16_clips_and_outputs_stereo_bytes():
    block = np.array([[-2.0], [0.0], [2.0]], dtype=np.float32)

    pcm = float_block_to_pcm16(block, channels=2)
    values = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)

    assert values.tolist() == [[-32767, -32767], [0, 0], [32767, 32767]]


class FakeDevice:
    name = "USB Audio"
    id = "test"

    def __init__(self, loopback=False):
        self.isloopback = loopback
        self.opened = threading.Event()
        self.active = threading.Event()
        self.closed = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.reads = 0
        self.fail_on = None

    def recorder(self, samplerate, channels):
        self.owner = threading.get_ident()
        self.channels = channels
        return self

    def __enter__(self):
        self.opened.set()
        return self

    def __exit__(self, *args):
        self.closed.set()

    def record(self, numframes):
        assert threading.get_ident() == self.owner
        self.reads += 1
        if self.reads > 1:
            self.active.set()
            assert self.release.wait(5)
            self.closed.wait(0.005)
        if self.reads == self.fail_on:
            raise OSError("device disconnected")
        return np.ones((numframes, self.channels), dtype=np.float32)


@pytest.fixture
def devices(monkeypatch):
    system, mic = FakeDevice(loopback=True), FakeDevice()
    backend = SimpleNamespace(
        default_speaker=lambda: system,
        default_microphone=lambda: mic,
        all_microphones=lambda include_loopback: [mic, system],
    )
    monkeypatch.setitem(sys.modules, "soundcard", backend)
    return system, mic


def test_disabled_audio_does_not_import_backends_or_create_files(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "soundcard", None)
    monkeypatch.setitem(sys.modules, "numpy", None)
    capture = AudioCapture()
    paths = capture.start(tmp_path / "output.mp4", system_audio=False, microphone=False)
    assert capture.stop() == paths == AudioCapturePaths(None, None)
    assert not list(tmp_path.iterdir())


def test_waits_for_real_streams_and_closes_wav_files(tmp_path, devices):
    capture = AudioCapture()
    paths = capture.start(tmp_path / "output.mp4")
    try:
        assert all(device.opened.is_set() for device in devices)
        assert all(device.active.wait(2) for device in devices)
        assert capture.poll_error() is None
    finally:
        assert capture.stop() == paths
    assert all(device.closed.is_set() for device in devices)
    for path in (paths.system, paths.microphone):
        with wave.open(str(path)) as stream:
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (2, 2, 48000)
            assert stream.getnframes() > 0


def test_microphone_startup_error_aborts_other_device_and_allows_restart(tmp_path, devices, monkeypatch):
    system, mic = devices
    mic.fail_on = 1

    def select_mic():
        assert system.opened.wait(2)
        return mic

    monkeypatch.setattr(sys.modules["soundcard"], "default_microphone", select_mic)
    capture = AudioCapture()
    with pytest.raises(MicrophoneAccessError, match="device disconnected"):
        capture.start(tmp_path / "broken.mp4")
    assert system.closed.is_set() and mic.closed.is_set()
    paths = capture.start(tmp_path / "retry.mp4", microphone=False)
    assert capture.stop() == paths
    assert paths.microphone is None
    assert capture.poll_error() is None


def test_existing_wav_is_never_overwritten(tmp_path, devices):
    path = tmp_path / "output.system.wav"
    path.write_bytes(b"original")
    with pytest.raises(AudioCaptureError):
        AudioCapture().start(tmp_path / "output.mp4", microphone=False)
    assert path.read_bytes() == b"original"
    assert not devices[0].opened.is_set()


def test_microphone_does_not_write_before_video_is_ready(tmp_path, devices):
    capture = AudioCapture()
    event = threading.Event()
    paths = capture.start(tmp_path / "output.mp4", system_audio=False, video_ready=event)
    try:
        assert devices[1].active.wait(2)
    finally:
        capture.stop()
    with wave.open(str(paths.microphone)) as stream:
        assert stream.getnframes() == 0


def test_mid_record_failure_reaches_poll_and_stop(tmp_path, devices):
    _, mic = devices
    mic.fail_on = 2
    capture = AudioCapture()
    capture.start(tmp_path / "output.mp4", system_audio=False)
    assert mic.closed.wait(2)
    capture._threads[0].join(2)
    assert "device disconnected" in capture.poll_error()
    with pytest.raises(AudioCaptureError, match="device disconnected"):
        capture.stop()


def test_wav_limit_closes_file_before_header_overflow(tmp_path, devices, monkeypatch):
    _, mic = devices
    monkeypatch.setattr(audio, "_MAX_WAV_BYTES", 4800 * 2 * 2)
    capture = AudioCapture()
    paths = capture.start(tmp_path / "output.mp4", system_audio=False)
    assert mic.closed.wait(3)
    with pytest.raises(AudioCaptureError, match="WAV"):
        capture.stop()
    with wave.open(str(paths.microphone)) as stream:
        assert stream.getnframes() == 4800


def test_stalled_capture_cannot_reuse_live_thread_or_mux_open_wav(tmp_path, devices, monkeypatch):
    system, _ = devices
    system.release.clear()
    monkeypatch.setattr(audio, "_STOP_TIMEOUT", 0.02)
    monkeypatch.setattr(audio, "_STALL_TIMEOUT", 0)
    capture = AudioCapture()
    paths = capture.start(tmp_path / "output.mp4", microphone=False)
    try:
        assert system.active.wait(2)
        assert "перестало отвечать" in capture.poll_error()
        with pytest.raises(AudioCaptureError, match="не завершило"):
            capture.stop()
        with pytest.raises(AudioCaptureError, match="уже идёт"):
            capture.start(tmp_path / "retry.mp4")
    finally:
        system.release.set()
        monkeypatch.setattr(audio, "_STOP_TIMEOUT", 3)
        assert capture.stop() == paths
    assert system.closed.is_set()


def test_startup_timeout_cancels_slow_device(tmp_path, devices, monkeypatch):
    _, mic = devices
    release = threading.Event()

    def slow_open():
        assert release.wait(5)
        return mic

    monkeypatch.setattr(sys.modules["soundcard"], "default_microphone", slow_open)
    monkeypatch.setattr(audio, "_START_TIMEOUT", 0.1)
    monkeypatch.setattr(audio, "_STOP_TIMEOUT", 0.02)
    capture = AudioCapture()
    try:
        with pytest.raises(AudioCaptureError, match="не ответило"):
            capture.start(tmp_path / "output.mp4", system_audio=False)
    finally:
        release.set()
        monkeypatch.setattr(audio, "_STOP_TIMEOUT", 3)
        capture.stop()
    assert not mic.opened.is_set()
