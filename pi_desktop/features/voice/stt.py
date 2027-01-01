"""Speech-to-text voice session for the DeepSeek edition of Pi Desktop.

Replaces Windows Voice Typing (Win+H) with a local microphone capture that
segments speech by silence and transcribes each utterance through DeepSeek's
ASR endpoint ``POST /v1/tools/asr`` (multipart fields ``file`` + ``language``,
JSON response ``{"text": ...}`` — the same route Kestrel Alopex uses).
Endpoint override: DEEPSEEK_STT_BASE_URL; language: DEEPSEEK_STT_LANGUAGE
(default en).  If the DeepSeek endpoint is not available, it falls back to the
local faster-whisper model already installed under
%LOCALAPPDATA%/PiDesktopCompanion/models/whisper.

Session timing (auto-send after 1 s punctuation / 3 s silence, 60 s idle
timeout, auto-listen after reply, Esc to end) stays in mascot.py unchanged.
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
import urllib.error
import urllib.request
import wave

from pi_desktop.paths import AGENT_DIR, DATA_DIR

SAMPLE_RATE = 16_000
CHUNK = 1600  # 100 ms
SILENCE_END = 0.8  # seconds of silence that closes one utterance
MIN_RMS = 260.0  # int16 energy gate (~quiet room noise floor is below this)
MAX_UTTERANCE = 25.0


def stt_state_path() -> Path:
    override = os.environ.get("PI_DESKTOP_STT_STATE")
    if override:
        return Path(override)
    return DATA_DIR / "stt_engine.txt"


def get_engine_preference() -> str:
    """Return the preferred STT engine: "deepseek" or "whisper"."""
    env = os.environ.get("PI_DESKTOP_STT_ENGINE")
    if env is not None:
        value = env.strip().lower()
        if value in ("deepseek", "whisper"):
            return value
    try:
        value = stt_state_path().read_text(encoding="utf-8").strip().lower()
        if value in ("deepseek", "whisper"):
            return value
    except Exception:
        pass
    return "deepseek"


def set_engine_preference(engine: str) -> str:
    """Persist the STT engine choice; returns the normalized value."""
    value = "whisper" if str(engine).strip().lower() in ("whisper", "local", "local-whisper") else "deepseek"
    path = stt_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return value


def _log(message: str) -> None:
    try:
        path = DATA_DIR / "mascot.log"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [stt] {message}\n")
    except Exception:
        pass


def _key_from_auth(auth: Path) -> str:
    try:
        data = json.loads(auth.read_text(encoding="utf-8"))
        entry = data.get("deepseek") or {}
        return str(entry.get("key") or "").strip()
    except Exception:
        return ""


def _deepseek_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    # Prefer the isolated Desktop sign-in, then reuse the standard Pi auth
    # entry created by `pi auth login deepseek`. Never write or copy the key.
    pi_auth = Path(os.environ.get("USERPROFILE") or Path.home()) / ".pi" / "agent" / "auth.json"
    return _key_from_auth(AGENT_DIR / "auth.json") or _key_from_auth(pi_auth)


def _wav_bytes(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return out.getvalue()


_API_RETRY_AT = 0.0
_API_COOLDOWN = 30.0
_WHISPER = None
_WHISPER_LOCK = threading.Lock()


def _transcribe_deepseek(wav: bytes) -> str:
    """POST the WAV to DeepSeek's ASR endpoint (same route as Kestrel Alopex)."""
    key = _deepseek_key()
    if not key:
        raise RuntimeError("no DeepSeek API key")
    base = (os.environ.get("DEEPSEEK_STT_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    path = "/tools/asr" if base.endswith("/v1") else "/v1/tools/asr"
    language = (os.environ.get("DEEPSEEK_STT_LANGUAGE") or "en").strip() or "en"
    boundary = "----pi-desktop-stt-boundary"
    parts = []
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n{language}\r\n".encode("utf-8")
    )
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
        f"{base}{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    text = str(payload.get("text") or "").strip()
    return " ".join(text.splitlines()).strip()


def _transcribe_whisper(wav: bytes) -> str:
    global _WHISPER
    with _WHISPER_LOCK:
        if _WHISPER is None:
            from faster_whisper import WhisperModel

            cache = DATA_DIR / "models" / "whisper"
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

    Preference is read per utterance so switching engines from the control
    pane takes effect immediately. DeepSeek API failures fall back to local
    whisper for that utterance, and the API is retried after a short cooldown
    instead of being disabled for the rest of the process lifetime.
    """
    global _API_RETRY_AT
    selected = (engine or get_engine_preference()).strip().lower()
    wav = _wav_bytes(pcm)
    if selected != "whisper" and time.monotonic() >= _API_RETRY_AT:
        try:
            text = _transcribe_deepseek(wav)
            if text:
                return text
            # Empty text: treat as silence, don't fall back.
            return ""
        except Exception as exc:
            _API_RETRY_AT = time.monotonic() + _API_COOLDOWN
            code = f" {exc.code}" if isinstance(exc, urllib.error.HTTPError) else ""
            _log(f"deepseek-api-unavailable {type(exc).__name__}{code} (falling back to local whisper)")
    try:
        return _transcribe_whisper(wav)
    except Exception as exc:
        _log(f"whisper-failed {type(exc).__name__}")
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
        silent = 0.0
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
                        silent = 0.0
                    elif speaking:
                        buf.extend(chunk)
                        silent += len(chunk) / 2.0 / SAMPLE_RATE
                        if silent >= SILENCE_END or now - started >= MAX_UTTERANCE:
                            if len(buf) > SAMPLE_RATE:  # at least ~0.5 s of audio
                                self._utterances.put(bytes(buf))
                            buf = bytearray()
                            speaking = False
                            silent = 0.0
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
