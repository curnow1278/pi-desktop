"""Record utterances and transcribe with DeepSeek, ElevenLabs, or local Whisper.

Cloud failures fall back to local Whisper. Prompt submission and voice-session
inactivity timers live in mascot.py.
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import queue
import struct
import threading
import time
from urllib.error import HTTPError
import urllib.request
import uuid
import wave

SAMPLE_RATE = 16_000
CHUNK = 1600  # 100 ms
SILENCE_END = 0.5  # seconds of silence that closes one utterance
MIN_RMS = 260.0  # int16 energy gate (~quiet room noise floor is below this)
MAX_UTTERANCE = 25.0

ENGINE_LABELS = {
    "deepseek": "DeepSeek STT (cloud)",
    "elevenlabs": "ElevenLabs Scribe v2 (cloud)",
    "whisper": "Local Whisper (offline)",
}


def _normalize_engine(engine: str) -> str:
    value = engine.strip().lower()
    return {"local": "whisper", "local-whisper": "whisper"}.get(value, value)


def stt_state_path() -> Path:
    override = os.environ.get("PI_DESKTOP_STT_STATE")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "stt_engine.txt"


def get_engine_preference() -> str:
    """Return the active STT engine, honoring an environment override."""
    override = _normalize_engine(os.environ.get("PI_DESKTOP_STT_ENGINE", ""))
    if override in ENGINE_LABELS:
        return override
    try:
        value = _normalize_engine(stt_state_path().read_text(encoding="utf-8"))
        if value in ENGINE_LABELS:
            return value
    except (OSError, UnicodeError):
        pass
    return "deepseek"


def set_engine_preference(engine: str) -> str:
    """Persist the STT engine choice; return the normalized value."""
    value = _normalize_engine(engine)
    if value not in ENGINE_LABELS:
        raise ValueError("Unknown speech-to-text engine")
    path = stt_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return value


def _log(message: str) -> None:
    try:
        path = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "mascot.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [stt] {message}\n")
    except Exception:
        pass


def _deepseek_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    auth = Path(os.environ.get("USERPROFILE") or Path.home()) / ".pi" / "agent" / "auth.json"
    try:
        data = json.loads(auth.read_text(encoding="utf-8"))
        entry = data.get("deepseek") or {}
        return str(entry.get("key") or "").strip()
    except Exception:
        return ""


def _wav_bytes(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return out.getvalue()


_API_RETRY_AT: dict[str, float] = {}
_API_COOLDOWN = 30.0
_WHISPER = None
_WHISPER_LOCK = threading.Lock()


class _MissingAPIKey(RuntimeError):
    pass


def _post_wav(url: str, wav: bytes, fields: dict[str, str], auth_header: str, credential: str) -> str:
    boundary = f"pi-desktop-stt-{uuid.uuid4().hex}"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        for name, value in fields.items()
    ]
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"speech.wav\"\r\nContent-Type: audio/wav\r\n\r\n"
        ).encode("utf-8")
        + wav
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    request.add_unredirected_header(auth_header, credential)
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.load(response)
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise ValueError("Invalid transcription response")
    return " ".join(text.splitlines()).strip()


def _transcribe_deepseek(wav: bytes) -> str:
    key = _deepseek_key()
    if not key:
        raise _MissingAPIKey()
    base = (os.environ.get("DEEPSEEK_STT_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    path = "/tools/asr" if base.endswith("/v1") else "/v1/tools/asr"
    language = (os.environ.get("DEEPSEEK_STT_LANGUAGE") or "en").strip() or "en"
    return _post_wav(f"{base}{path}", wav, {"language": language}, "Authorization", f"Bearer {key}")


def _transcribe_elevenlabs(wav: bytes) -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        raise _MissingAPIKey()
    return _post_wav("https://api.elevenlabs.io/v1/speech-to-text", wav,
                     {"model_id": "scribe_v2", "tag_audio_events": "false"}, "xi-api-key", key)


def _transcribe_whisper(wav: bytes) -> str:
    global _WHISPER
    with _WHISPER_LOCK:
        if _WHISPER is None:
            from faster_whisper import WhisperModel

            cache = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "models" / "whisper"
            model_name = os.environ.get("PI_DESKTOP_WHISPER_MODEL", "base.en").strip() or "base.en"
            _WHISPER = WhisperModel(model_name, device="cpu", compute_type="int8", download_root=str(cache))
        model = _WHISPER
    audio = _pcm_from_wav(wav)
    import numpy as np

    samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
    segments, _info = model.transcribe(samples, language="en", vad_filter=True)
    return " ".join(seg.text.strip() for seg in segments).strip()


def _pcm_from_wav(wav: bytes) -> bytes:
    with wave.open(io.BytesIO(wav), "rb") as reader:
        return reader.readframes(reader.getnframes())


def transcribe(pcm: bytes, engine: str | None = None) -> str:
    """Transcribe one utterance using the selected engine.

    Read the preference per utterance. Each cloud engine has its own cooldown
    and falls back only to local Whisper, never to the other cloud provider.
    """
    selected = _normalize_engine(engine or get_engine_preference())
    wav = _wav_bytes(pcm)
    cloud = {"deepseek": _transcribe_deepseek, "elevenlabs": _transcribe_elevenlabs}.get(selected)
    if cloud is not None and time.monotonic() >= _API_RETRY_AT.get(selected, 0.0):
        try:
            return cloud(wav)  # A valid empty transcript is silence, not a failure.
        except Exception as exc:
            _API_RETRY_AT[selected] = time.monotonic() + _API_COOLDOWN
            # Do not log response bodies, URLs, transcripts, or credential-bearing exceptions.
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            _log(f"{selected}-api-unavailable {reason} (falling back to local whisper)")
    try:
        return _transcribe_whisper(wav)
    except Exception as exc:
        _log(f"whisper-failed {type(exc).__name__}: {exc}")
        return ""


class VoiceSession:
    """Record the microphone until stopped; emit transcribed utterance text."""

    def __init__(self, emit) -> None:
        self.emit = emit
        self._stop = threading.Event()
        self._chunks: "queue.Queue[bytes]" = queue.Queue()
        self._utterances: "queue.Queue[bytes]" = queue.Queue()
        self._capture_thread = None
        self._worker_thread = None

    def start(self) -> None:
        if self._capture_thread is not None:
            return
        self._capture_thread = threading.Thread(target=self._capture_loop, name="stt-capture", daemon=True)
        self._worker_thread = threading.Thread(target=self._worker_loop, name="stt-worker", daemon=True)
        self._capture_thread.start()
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._utterances.put(b"")

    def _capture_loop(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as exc:
            _log(f"import-failed {type(exc).__name__}: {exc}")
            return

        def callback(indata, frames, t, status):
            self._chunks.put(bytes(indata))

        buf = bytearray()
        speaking = False
        silent_samples = 0
        silence_end_samples = round(SILENCE_END * SAMPLE_RATE)
        started = 0.0
        try:
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                blocksize=CHUNK, callback=callback,
            ):
                while not self._stop.is_set():
                    try:
                        chunk = self._chunks.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32)
                    rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0
                    now = time.monotonic()
                    if rms >= MIN_RMS:
                        if not speaking:
                            speaking = True
                            started = now
                            buf = bytearray()
                        buf.extend(chunk)
                        silent_samples = 0
                    elif speaking:
                        buf.extend(chunk)
                        silent_samples += len(samples)
                        if silent_samples >= silence_end_samples or now - started >= MAX_UTTERANCE:
                            if len(buf) > SAMPLE_RATE:  # at least ~0.5 s of audio
                                self._utterances.put(bytes(buf))
                            buf = bytearray()
                            speaking = False
                            silent_samples = 0
        except Exception as exc:
            _log(f"capture-error {type(exc).__name__}: {exc}")
        if buf and speaking:
            self._utterances.put(bytes(buf))

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                pcm = self._utterances.get(timeout=0.2)
            except queue.Empty:
                continue
            if not pcm:
                continue
            text = transcribe(pcm)
            if text and not self._stop.is_set():
                self.emit(text)
