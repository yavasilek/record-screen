from __future__ import annotations

import sys
import threading
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Iterator

if TYPE_CHECKING:
    import numpy as np


_START_TIMEOUT = 10.0
_STOP_TIMEOUT = 3.0
_STALL_TIMEOUT = 10.0
_MAX_WAV_BYTES = (1 << 32) - 1 - 36  # RIFF chunk size includes the 36-byte PCM header.


class AudioCaptureError(RuntimeError):
    pass


class MicrophoneAccessError(AudioCaptureError):
    pass


@dataclass(frozen=True)
class AudioCapturePaths:
    system: Path | None
    microphone: Path | None


def microphone_permission_help() -> str:
    return (
        "Не удалось открыть микрофон.\n"
        "Откройте Параметры Windows -> Конфиденциальность и безопасность -> Микрофон, "
        "затем разрешите доступ к микрофону для классических приложений."
    )


def choose_loopback_microphone(
    microphones: Iterable[object], default_speaker_name: str, speaker_id: str | None = None
) -> object:
    for mic in microphones:
        if not getattr(mic, "isloopback", False):
            continue
        # Two Windows endpoints can have identical display names.
        if speaker_id:
            if getattr(mic, "id", None) == speaker_id:
                return mic
        elif default_speaker_name and getattr(mic, "name", "").casefold() == default_speaker_name.casefold():
            return mic

    raise AudioCaptureError("Не найден WASAPI loopback для устройства вывода по умолчанию.")


def float_block_to_pcm16(block: np.ndarray, channels: int = 2) -> bytes:
    import numpy as np

    samples = np.asarray(block, dtype=np.float32)
    if samples.ndim == 1:
        samples = samples.reshape(-1, 1)
    if samples.ndim != 2 or not samples.size:
        raise AudioCaptureError("Аудиоустройство не вернуло данные.")

    if samples.shape[1] < channels:
        samples = np.repeat(samples[:, :1], channels, axis=1)
    elif samples.shape[1] > channels:
        samples = samples[:, :channels]

    clipped = np.clip(samples, -1.0, 1.0)
    clipped *= 32767
    return clipped.astype("<i2").tobytes()


@contextmanager
def _audio_thread() -> Iterator[None]:
    if sys.platform != "win32":
        yield
        return

    # SoundCard initializes COM on its importing thread only. WASAPI needs
    # a matching initialize/uninitialize pair in every capture thread.
    import ctypes

    ole32 = ctypes.OleDLL("ole32")
    ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    try:
        yield
    finally:
        ole32.CoUninitialize.restype = None
        ole32.CoUninitialize()


class AudioCapture:
    def __init__(self, sample_rate: int = 48_000, channels: int = 2) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.paths: AudioCapturePaths | None = None
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._errors: list[AudioCaptureError] = []
        self._last_block: dict[str, float] = {}

    def start(
        self,
        output_path: Path,
        system_audio: bool = True,
        microphone: bool = True,
        *,
        video_ready: threading.Event | None = None,
    ) -> AudioCapturePaths:
        if self._stop_event.is_set():
            # A driver can finish after the previous stop timed out.
            self._threads = [thread for thread in self._threads if thread.is_alive()]
        if self._threads:
            raise AudioCaptureError("Запись аудио уже идёт.")

        self.paths = AudioCapturePaths(
            system=output_path.with_suffix(".system.wav") if system_audio else None,
            microphone=output_path.with_suffix(".microphone.wav") if microphone else None,
        )
        self._stop_event.clear()
        self._errors.clear()
        self._last_block.clear()
        if not system_audio and not microphone:
            return self.paths

        try:
            import soundcard as sc
        except Exception as exc:
            raise AudioCaptureError(f"Не удалось загрузить модуль записи звука. {exc}") from exc

        output_path.parent.mkdir(parents=True, exist_ok=True)
        sources = (("Системный звук", self.paths.system), ("Микрофон", self.paths.microphone))
        ready = threading.Barrier(1 + sum(path is not None for _, path in sources))
        try:
            for name, path in sources:
                if path is None:
                    continue
                thread = threading.Thread(
                    target=self._record_device,
                    args=(sc, path, name, path == self.paths.microphone, ready, video_ready),
                    name=name,
                    daemon=True,
                )
                thread.start()
                self._threads.append(thread)
            ready.wait(timeout=_START_TIMEOUT)
        except BaseException as exc:
            ready.abort()
            self._stop_and_join()
            if isinstance(exc, threading.BrokenBarrierError):
                if self._errors:
                    raise self._errors[0] from None
                raise AudioCaptureError("Аудиоустройство не ответило при запуске записи.") from None
            raise
        return self.paths

    def poll_error(self) -> str | None:
        if self._errors:
            return str(self._errors[0])
        now = time.monotonic()
        for thread in self._threads:
            if now - self._last_block.get(thread.name, now) >= _STALL_TIMEOUT:
                return f"{thread.name}. Аудиоустройство перестало отвечать."
        return None

    def stop(self) -> AudioCapturePaths | None:
        if not self._threads:
            return self.paths

        self._stop_and_join()
        if self._threads:
            raise AudioCaptureError("Аудиоустройство не завершило запись. Дождитесь его отключения.")
        if self._errors:
            raise self._errors[0]
        return self.paths

    def _stop_and_join(self) -> None:
        self._stop_event.set()
        deadline = time.monotonic() + _STOP_TIMEOUT
        for thread in self._threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        # Never clear the stop event or mux a WAV still owned by a blocked driver.
        self._threads = [thread for thread in self._threads if thread.is_alive()]

    def _record_device(
        self, sc, path: Path, name: str, is_mic: bool, ready: threading.Barrier,
        video_ready: threading.Event | None,
    ) -> None:
        opening_mic = False
        started = False
        try:
            with _audio_thread(), path.open("xb") as raw, wave.open(raw, "wb") as wav_file:
                wav_file.setnchannels(self.channels)
                wav_file.setsampwidth(2)
                wav_file.setframerate(self.sample_rate)
                if is_mic:
                    opening_mic = True
                    device = sc.default_microphone()
                else:
                    speaker = sc.default_speaker()
                    device = choose_loopback_microphone(
                        sc.all_microphones(include_loopback=True), speaker.name, getattr(speaker, "id", None)
                    )
                if self._stop_event.is_set():
                    return
                with device.recorder(samplerate=self.sample_rate, channels=self.channels) as recorder:
                    # Check the real stream before starting video. Discard the
                    # first samples, recorded before all sources were ready.
                    first = recorder.record(numframes=max(1, self.sample_rate // 20))
                    if not len(first):
                        raise AudioCaptureError("Аудиоустройство не вернуло данные.")
                    opening_mic = False
                    ready.wait()
                    started = True
                    self._last_block[name] = time.monotonic()
                    block_frames = max(1, self.sample_rate // 10)
                    written = 0
                    while not self._stop_event.is_set():
                        block = recorder.record(numframes=block_frames)
                        # Keep the device buffers drained while the video encoder starts.
                        if video_ready is not None and not video_ready.is_set():
                            self._last_block[name] = time.monotonic()
                            continue
                        pcm = float_block_to_pcm16(block, channels=self.channels)
                        written += len(pcm)
                        if written > _MAX_WAV_BYTES:
                            raise AudioCaptureError("Достигнут предел размера файла WAV.")
                        wav_file.writeframes(pcm)
                        self._last_block[name] = time.monotonic()
        except threading.BrokenBarrierError:
            return
        except Exception as exc:
            if opening_mic:
                self._errors.append(MicrophoneAccessError(f"{microphone_permission_help()}\n\n{exc}"))
            else:
                self._errors.append(AudioCaptureError(f"{name}. {exc}"))
            self._stop_event.set()
            if not started:
                ready.abort()
