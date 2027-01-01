"""Optional local speech output using Windows SAPI."""

from __future__ import annotations

import os
import re
import subprocess

_SCRIPT = r"""
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new()
Add-Type -AssemblyName System.Speech
$text = [Console]::In.ReadToEnd()
if (-not $text) { return }
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
$speaker.Rate = 1
try { $speaker.Speak($text) } finally { $speaker.Dispose() }
"""


def enabled() -> bool:
    # Off by default; the desktop assistant is text-only unless explicitly enabled.
    return os.environ.get("PI_DESKTOP_TTS", "0") == "1"


def clean_for_speech(text: str, limit: int = 700) -> str:
    text = re.sub(r"```.*?```", " code block omitted. ", text, flags=re.S)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", " link ", text)
    text = re.sub(r"[`*_#>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


class Speaker:
    def __init__(self) -> None:
        self._proc = None

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def speak(self, text: str, done=None) -> bool:
        clean = clean_for_speech(text)
        if not enabled() or not clean:
            if done:
                done()
            return False
        import threading

        def run() -> None:
            try:
                self._proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self._proc.communicate(clean.encode("utf-8"), timeout=90)
            except Exception:
                pass
            finally:
                self._proc = None
                if done:
                    done()

        threading.Thread(target=run, name="pi-desktop-tts", daemon=True).start()
        return True
