import io
import json
import os
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from pi_desktop.features.chat.mascot import Mascot
from pi_desktop.features.voice import stt


class SpeechToTextTests(unittest.TestCase):
    def test_elevenlabs_selection_is_saved_and_env_override_still_wins(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, clear=True):
            path = Path(directory) / "engine.txt"
            os.environ["PI_DESKTOP_STT_STATE"] = str(path)
            self.assertEqual(stt.get_engine_preference(), "deepseek")
            self.assertEqual(stt.set_engine_preference(" ElevenLabs "), "elevenlabs")
            self.assertEqual(stt.get_engine_preference(), "elevenlabs")
            self.assertEqual(path.read_text(encoding="utf-8"), "elevenlabs")
            os.environ["PI_DESKTOP_STT_ENGINE"] = "whisper"
            self.assertEqual(stt.get_engine_preference(), "whisper")
            del os.environ["PI_DESKTOP_STT_ENGINE"]
            self.assertEqual(stt.get_engine_preference(), "elevenlabs")

    def test_menu_handler_saves_and_reports_elevenlabs(self):
        mascot = Mock()
        with (TemporaryDirectory() as directory, patch.dict(os.environ, clear=True),
              patch("pi_desktop.features.chat.mascot.log_line")):
            os.environ["PI_DESKTOP_STT_STATE"] = str(Path(directory) / "engine.txt")
            Mascot.set_stt_engine_choice(mascot, "elevenlabs")
            mascot.set_caption.assert_called_once_with("Speech-to-text: ElevenLabs Scribe v2 (cloud)", 4)
            self.assertEqual(stt.get_engine_preference(), "elevenlabs")

    def test_elevenlabs_request_uses_scribe_v2_and_env_key(self):
        pcm = b"\x01\x00" * 32
        with (patch.dict(os.environ, {"ELEVENLABS_API_KEY": "test-key"}, clear=True),
              patch.dict(stt._API_RETRY_AT, clear=True),
              patch.object(stt.urllib.request, "urlopen", return_value=io.BytesIO(
                  json.dumps({"text": "Hello.\nAnother line."}).encode())) as send,
              patch.object(stt, "_transcribe_deepseek") as deepseek,
              patch.object(stt, "_transcribe_whisper") as whisper):
            self.assertEqual(stt.transcribe(pcm, "elevenlabs"), "Hello. Another line.")
        deepseek.assert_not_called()
        whisper.assert_not_called()
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.elevenlabs.io/v1/speech-to-text")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Xi-api-key"), "test-key")
        self.assertNotIn("Xi-api-key", request.headers)  # not forwarded on redirects
        mime = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: " + request.get_header("Content-type").encode() + b"\r\n\r\n" + request.data)
        parts = {part.get_param("name", header="content-disposition"): part for part in mime.iter_parts()}
        self.assertEqual(parts["model_id"].get_content(), "scribe_v2")
        self.assertEqual(parts["tag_audio_events"].get_content(), "false")
        self.assertEqual(parts["file"].get_content_type(), "audio/wav")
        self.assertEqual(stt._pcm_from_wav(parts["file"].get_content()), pcm)

    def test_elevenlabs_missing_key_uses_only_local_fallback(self):
        with (patch.dict(os.environ, clear=True), patch.dict(stt._API_RETRY_AT, clear=True),
              patch.object(stt.urllib.request, "urlopen") as send,
              patch.object(stt, "_log") as log,
              patch.object(stt, "_transcribe_whisper", return_value="local")):
            self.assertEqual(stt.transcribe(b"", "elevenlabs"), "local")
        send.assert_not_called()
        log.assert_called_once_with("elevenlabs-api-unavailable _MissingAPIKey (falling back to local whisper)")

    def test_cooldowns_are_independent_and_errors_do_not_log_provider_data(self):
        error = HTTPError("https://api.elevenlabs.io/v1/speech-to-text", 401, "private provider detail", {}, None)
        with (patch.dict(stt._API_RETRY_AT, clear=True),
              patch.object(stt, "_log") as log,
              patch.object(stt.time, "monotonic", return_value=100.0) as clock,
              patch.object(stt, "_transcribe_elevenlabs", side_effect=[error, "recovered"]) as elevenlabs,
              patch.object(stt, "_transcribe_deepseek", return_value="deepseek"),
              patch.object(stt, "_transcribe_whisper", return_value="local")):
            self.assertEqual(stt.transcribe(b"", "elevenlabs"), "local")
            self.assertEqual(stt.transcribe(b"", "elevenlabs"), "local")
            elevenlabs.assert_called_once()
            self.assertEqual(stt.transcribe(b"", "deepseek"), "deepseek")
            clock.return_value = 131.0
            self.assertEqual(stt.transcribe(b"", "elevenlabs"), "recovered")
            log.assert_called_once_with("elevenlabs-api-unavailable HTTP 401 (falling back to local whisper)")
