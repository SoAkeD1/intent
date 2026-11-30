"""Voice input: record from the microphone, transcribe locally with Whisper."""
from __future__ import annotations

import threading

import numpy as np

from .config import section
from .device import device

_asr = None


def _model():
    global _asr
    if _asr is None:
        from transformers import pipeline
        _asr = pipeline("automatic-speech-recognition", model=section("voice")["whisper_model"], device=device())
    return _asr


class Recorder:
    """Start/stop microphone capture (push-to-talk)."""

    def __init__(self):
        cfg = section("voice")
        self.rate = cfg["sample_rate"]
        self.max_frames = cfg["max_seconds"] * self.rate
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self._lock = threading.Lock()

    def start(self):
        import sounddevice as sd

        self._chunks = []

        def cb(indata, frames, t, status):
            with self._lock:
                if sum(len(c) for c in self._chunks) < self.max_frames:
                    self._chunks.append(indata[:, 0].copy())

        self._stream = sd.InputStream(samplerate=self.rate, channels=1, dtype="float32", callback=cb)
        self._stream.start()

    def stop(self) -> np.ndarray:
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        with self._lock:
            return np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype="float32")


def transcribe(audio: np.ndarray, rate: int | None = None) -> str:
    rate = rate or section("voice")["sample_rate"]
    if audio.size < rate * 0.3:
        raise ValueError("Recording too short; hold the key while speaking.")
    result = _model()({"raw": audio, "sampling_rate": rate},
                      generate_kwargs={"task": "transcribe"}, return_timestamps=audio.size > 30 * rate)
    return result["text"].strip()


def transcribe_file(file: str) -> str:
    """Transcribe a WAV file (used by tests and the CLI)."""
    import wave

    with wave.open(file, "rb") as w:
        rate = w.getframerate()
        raw = w.readframes(w.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype("float32") / 32768.0
        if w.getnchannels() > 1:
            audio = audio.reshape(-1, w.getnchannels()).mean(axis=1)
    if rate != 16000:   # Whisper expects 16 kHz; resample linearly
        n = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio), n, endpoint=False), np.arange(len(audio)), audio).astype("float32")
        rate = 16000
    return transcribe(audio, rate)
