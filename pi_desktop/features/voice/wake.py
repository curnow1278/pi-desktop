"""Offline wake-word listener for the Pi desktop mascot.

Only listens for English wake phrases ("Hey Pi", "Hey there", "Hey buddy", ...) using a tiny local Vosk
grammar model. After waking, the microphone is released and the mascot hands
command dictation to the STT session in the floating input box.

All failures are reported as events. Missing audio devices or model files
leave the mascot usable with the // shortcut.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import queue
import re
import threading

SAMPLE_RATE = 16_000
WAKE_PHRASES = [
    "hey pi", "hey pie", "hey pea", "hi pi", "hi pie",
    "hey there", "hi there",
    "hey buddy", "hi buddy", "hey body", "hi body",
    "hey dear", "hi dear", "hey deer", "hi deer",
    "hey dare", "hi dare", "hey their", "hi their",
    "hey pier", "hi pier", "hay pi", "hay there",
]
WAKE_GRAMMAR = json.dumps(WAKE_PHRASES + ["[unk]"])
MODEL_DIR_NAMES = {
    "en": "vosk-model-small-en-us-0.15",
    "zh": "vosk-model-small-cn-0.22",
}
MODEL_ENV = {"en": "PI_DESKTOP_VOSK_MODEL", "zh": "PI_DESKTOP_VOSK_MODEL_ZH"}
WAKE_RE = re.compile(
    r"\b(?:hey|hi|hay|high|hai)\s+(?:pi|pie|pea|pee|p|bye|buy|by|bi|be|bee|b|v|fee|fi|"
    r"there|their|dere|dear|deer|dare|pier|peer|they'?re|they\s+re|"
    r"buddy|buddie|budy|bud|body|bodi)\b"
    r"|\b(?:i|eye)\s+(?:pi|pie|pea|pee|p|there|their|they'?re|they\s+re)\b",
    re.IGNORECASE,
)
SILENCE_TIMEOUT = 60.0
CANCEL_PHRASES = {"cancel", "stop", "never mind", "nevermind", "stop listening", "cancel listening", "forget it"}
CANCEL_ZH = {"取消", "算了", "停止", "不用了", "停", "取消监听", "停止监听", "不用"}


def model_path(language: str = "en") -> Path:
    lang = language if language in MODEL_DIR_NAMES else "en"
    override = os.environ.get(MODEL_ENV[lang])
    if override:
        return Path(override)
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / "PiDesktop" / "models" / MODEL_DIR_NAMES[lang]


def porcupine_config():
    """Return (access_key, keyword_paths, builtin_keywords, sensitivities) or None.

    Configuration:
      - Access key: PICOVOICE_ACCESS_KEY env, or %LOCALAPPDATA%/PiDesktop/picovoice_key.txt
      - Custom .ppn paths: PI_DESKTOP_PORCUPINE_KEYWORD_PATH (semicolon separated),
        or hey_pi_windows.ppn / hey_there_windows.ppn / hi_there_windows.ppn files
        in %LOCALAPPDATA%/PiDesktop/models/
      - Built-in fallback keyword for testing: PI_DESKTOP_PORCUPINE_KEYWORD=jarvis
      - Sensitivity: PI_DESKTOP_WAKE_SENSITIVITY (default 0.65)
    """
    try:
        import pvporcupine
    except Exception:
        return None
    key = os.environ.get("PICOVOICE_ACCESS_KEY", "").strip()
    if not key:
        key_path = Path(os.environ.get("PI_DESKTOP_PICOVOICE_KEY_PATH") or
                        (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "picovoice_key.txt"))
        try:
            key = key_path.read_text(encoding="utf-8").strip()
        except Exception:
            key = ""
    if not key:
        return None
    try:
        sensitivity = float(os.environ.get("PI_DESKTOP_WAKE_SENSITIVITY", "0.65"))
    except Exception:
        sensitivity = 0.65
    sensitivity = max(0.05, min(0.95, sensitivity))

    raw_paths = os.environ.get("PI_DESKTOP_PORCUPINE_KEYWORD_PATH", "")
    paths = [p.strip().strip('"') for p in raw_paths.split(";") if p.strip()]
    if not paths:
        model_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "models"
        for name in ("hey_pi_windows.ppn", "hey_pi.ppn", "hey_there_windows.ppn", "hi_there_windows.ppn"):
            candidate = model_dir / name
            if candidate.exists():
                paths.append(str(candidate))
    if paths:
        existing = [p for p in paths if Path(p).exists()]
        if existing:
            return key, existing, [], [sensitivity] * len(existing)
    builtin = os.environ.get("PI_DESKTOP_PORCUPINE_KEYWORD", "").strip().lower()
    if builtin and builtin in pvporcupine.KEYWORDS:
        return key, [], [builtin], [sensitivity]
    return None


def whisper_model_dir():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "models" / "whisper"


def wake_engine_preference() -> str:
    # Local faster-whisper is the default wake-word recognizer; set
    # PI_DESKTOP_WAKE_ENGINE=auto| vosk|porcupine to override explicitly.
    return os.environ.get("PI_DESKTOP_WAKE_ENGINE", "whisper").strip().lower()


def is_wake(text: str) -> bool:
    clean = re.sub(r"[^a-z'\s]", " ", (text or "").lower())
    clean = " ".join(clean.split())
    return bool(WAKE_RE.search(clean))


def is_cancel(text: str) -> bool:
    raw = (text or "").strip()
    zh = re.sub(r"[\s，。！？、,.!?]", "", raw)
    if zh in CANCEL_ZH:
        return True
    clean = re.sub(r"[^a-z ]", " ", raw.lower())
    return " ".join(clean.split()) in CANCEL_PHRASES


class StreamResampler:
    """Streaming linear resampler for int16 mono audio chunks."""

    def __init__(self, source_rate: float, target_rate: float = SAMPLE_RATE) -> None:
        self.step = float(source_rate) / float(target_rate)
        self.tail = None
        self.phase = 0.0

    def process(self, chunk):
        import numpy as np

        x = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if x.size == 0:
            return np.zeros(0, dtype=np.int16)
        if self.tail is not None and self.tail.size:
            x = np.concatenate((self.tail, x))
        if self.step == 1.0:
            self.tail = x[-1:].copy()
            return x.astype(np.int16)
        if x.size < 2:
            self.tail = x.copy()
            return np.zeros(0, dtype=np.int16)
        span = (x.size - 1 - self.phase) / self.step
        if span < 0:
            self.tail = x.copy()
            return np.zeros(0, dtype=np.int16)
        count = int(math.floor(span)) + 1
        positions = self.phase + np.arange(count, dtype=np.float32) * self.step
        out = np.interp(positions, np.arange(x.size, dtype=np.float32), x).astype(np.int16)
        next_pos = float(positions[-1]) + self.step
        keep_from = int(math.floor(next_pos))
        if keep_from >= x.size:
            self.tail = np.zeros(0, dtype=np.float32)
            self.phase = next_pos - x.size
        else:
            self.tail = x[keep_from:].copy()
            self.phase = next_pos - keep_from
        return out


class VoiceEngine:
    """One-shot wake listener; emits ``{"type":"wake"}`` and exits."""

    def __init__(self, emit, *, model=None) -> None:
        self.emit = emit
        self.model = Path(model) if model else model_path("en")
        self.stop_event = threading.Event()
        self.thread = None
        self._stream = None

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="pi-desktop-wake", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        stream = self._stream
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.5)

    def _fail(self, message: str) -> None:
        self.emit({"type": "error", "message": message})

    def _run(self) -> None:
        engine = wake_engine_preference()
        if engine in ("auto", "porcupine"):
            cfg = porcupine_config()
            if cfg is not None:
                try:
                    self._run_porcupine(cfg)
                    return
                except Exception as exc:
                    self.emit({"type": "wake-info", "text": f"porcupine-failed {type(exc).__name__}"})
                    self._stream = None
        if engine in ("auto", "whisper"):
            try:
                self._run_whisper()
                return
            except Exception as exc:
                self.emit({"type": "wake-info", "text": f"whisper-failed {type(exc).__name__}"})
                self._stream = None
        self._run_vosk()

    def _run_whisper(self) -> None:
        """Free local wake detector: VAD/energy-gated faster-whisper base.en."""
        import collections
        import numpy as np
        import sounddevice as sd
        from faster_whisper import WhisperModel

        model_name = os.environ.get("PI_DESKTOP_WHISPER_MODEL", "base.en").strip() or "base.en"
        cache_dir = whisper_model_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
        model = WhisperModel(
            model_name, device="cpu", compute_type="int8",
            download_root=str(cache_dir), local_files_only=True,
        )
        self.emit({"type": "wake-info", "text": f"engine=whisper {model_name}"})

        audio_q: queue.Queue = queue.Queue(maxsize=64)
        try:
            default = sd.query_devices(kind="input")
            device_rate = float(default["default_samplerate"] or SAMPLE_RATE)
        except Exception as exc:
            raise RuntimeError(f"microphone input unavailable: {type(exc).__name__}")
        resampler = StreamResampler(device_rate, float(SAMPLE_RATE))
        block_seconds = 0.1
        block_samples = int(SAMPLE_RATE * block_seconds)
        blocksize = max(800, int(device_rate * block_seconds))

        def callback(indata, frames, time_info, status):
            try:
                audio_q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        def transcribe(audio_blocks) -> str:
            audio = np.concatenate(audio_blocks).astype(np.float32) / 32768.0
            if audio.size < SAMPLE_RATE * 0.25:
                return ""
            segments, _info = model.transcribe(
                audio, beam_size=1, language="en", vad_filter=False,
                condition_on_previous_text=False,
            )
            return " ".join(seg.text.strip() for seg in segments).strip()

        try:
            self._stream = sd.RawInputStream(
                samplerate=device_rate, blocksize=blocksize, dtype="int16",
                channels=1, callback=callback,
            )
            self._stream.start()
            pre_roll = collections.deque(maxlen=4)
            utterance = []
            active = False
            silence_blocks = 0
            speech_blocks = 0
            noise_floor = 20.0
            while not self.stop_event.is_set():
                try:
                    raw = audio_q.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    pcm = resampler.process(np.frombuffer(raw, dtype=np.int16))
                except Exception:
                    continue
                if pcm.size == 0:
                    continue
                rms = float(np.sqrt(np.mean((pcm.astype(np.float32) / 32768.0) ** 2))) * 32768.0
                if not active:
                    if rms < 140:
                        noise_floor = 0.97 * noise_floor + 0.03 * max(rms, 5.0)
                    threshold = max(150.0, noise_floor * 4.2)
                    if rms > threshold:
                        active = True
                        utterance = list(pre_roll) + [pcm]
                        pre_roll.clear()
                        silence_blocks = 0
                        speech_blocks = 1
                    else:
                        pre_roll.append(pcm)
                    continue
                utterance.append(pcm)
                if rms > threshold * 0.58:
                    silence_blocks = 0
                    speech_blocks += 1
                else:
                    silence_blocks += 1
                if silence_blocks >= 5 or len(utterance) * block_seconds >= 4.0:
                    active = False
                    had_speech = speech_blocks * block_seconds >= 0.15
                    blocks = utterance
                    utterance = []
                    pre_roll.clear()
                    if had_speech:
                        text = transcribe(blocks)
                        if text:
                            # Always report what Whisper heard (mascot.log wake-debug)
                            # so missed wake phrases can be diagnosed.
                            self.emit({"type": "wake-debug", "text": text[:80]})
                            if is_wake(text):
                                self.emit({"type": "wake"})
                                return
        finally:
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _run_porcupine(self, cfg) -> None:
        import numpy as np
        import sounddevice as sd
        import pvporcupine

        key, paths, builtin, sensitivities = cfg
        kwargs = {"access_key": key, "sensitivities": sensitivities}
        if paths:
            kwargs["keyword_paths"] = paths
        else:
            kwargs["keywords"] = builtin
        handle = pvporcupine.create(**kwargs)
        self.emit({"type": "wake-info", "text": "engine=porcupine"})
        audio_q: queue.Queue = queue.Queue(maxsize=64)
        frame_length = int(handle.frame_length)
        try:
            default = sd.query_devices(kind="input")
            device_rate = float(default["default_samplerate"] or handle.sample_rate)
        except Exception:
            device_rate = float(handle.sample_rate)
        resampler = StreamResampler(device_rate, float(handle.sample_rate))

        def callback(indata, frames, time_info, status):
            try:
                audio_q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        try:
            self._stream = sd.RawInputStream(
                samplerate=device_rate, blocksize=max(800, int(device_rate * 0.05)),
                dtype="int16", channels=1, callback=callback,
            )
            self._stream.start()
            pending = bytearray()
            frame_bytes = frame_length * 2
            while not self.stop_event.is_set():
                try:
                    raw = audio_q.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    pcm16 = resampler.process(np.frombuffer(raw, dtype=np.int16)).tobytes()
                except Exception:
                    continue
                pending.extend(pcm16)
                while len(pending) >= frame_bytes and not self.stop_event.is_set():
                    chunk = bytes(pending[:frame_bytes])
                    del pending[:frame_bytes]
                    pcm = np.frombuffer(chunk, dtype=np.int16).tolist()
                    if handle.process(pcm) >= 0:
                        self.emit({"type": "wake"})
                        return
        finally:
            try:
                handle.delete()
            except Exception:
                pass
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _run_vosk(self) -> None:
        self.emit({"type": "wake-info", "text": "engine=vosk"})
        try:
            import numpy as np
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except Exception as exc:
            self._fail(f"Voice unavailable: {type(exc).__name__}")
            return
        if not self.model.exists():
            self._fail("Voice wake model missing")
            return
        try:
            SetLogLevel(-1)
            model = Model(str(self.model))
        except Exception as exc:
            self._fail(f"Voice model failed: {type(exc).__name__}")
            return

        recognizer = KaldiRecognizer(model, SAMPLE_RATE, WAKE_GRAMMAR)
        audio_q: queue.Queue = queue.Queue(maxsize=32)
        try:
            default = sd.query_devices(kind="input")
            device_rate = float(default["default_samplerate"] or SAMPLE_RATE)
            resampler = StreamResampler(device_rate)
        except Exception as exc:
            self._fail(f"Microphone unavailable: {type(exc).__name__}")
            return

        def callback(indata, frames, time_info, status):
            try:
                audio_q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        try:
            self._stream = sd.RawInputStream(
                samplerate=device_rate,
                blocksize=max(800, int(device_rate * 0.1)),
                dtype="int16",
                channels=1,
                callback=callback,
            )
            self._stream.start()
            while not self.stop_event.is_set():
                try:
                    raw = audio_q.get(timeout=0.15)
                except queue.Empty:
                    continue
                try:
                    pcm = resampler.process(np.frombuffer(raw, dtype=np.int16)).tobytes()
                except Exception:
                    continue
                if not pcm:
                    continue
                hit = False
                partial = ""
                if recognizer.AcceptWaveform(pcm):
                    hit = is_wake(json.loads(recognizer.Result()).get("text", ""))
                else:
                    partial = json.loads(recognizer.PartialResult()).get("partial", "")
                    hit = is_wake(partial)
                if hit:
                    self.emit({"type": "wake"})
                    return
                if os.environ.get("PI_DESKTOP_WAKE_DEBUG") == "1" and partial:
                    if partial != getattr(self, "_last_debug_partial", ""):
                        self._last_debug_partial = partial
                        self.emit({"type": "wake-debug", "text": partial})
        except Exception as exc:
            self._fail(f"Wake listener stopped: {type(exc).__name__}")
        finally:
            try:
                if self._stream is not None:
                    self._stream.stop()
                    self._stream.close()
            except Exception:
                pass
            self._stream = None
