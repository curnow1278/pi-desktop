from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pi_desktop.features.voice import stt, wake


class DeepSeekSttTests(unittest.TestCase):
    def setUp(self):
        self.old_retry = stt._API_RETRY_AT
        stt._API_RETRY_AT = 0.0

    def tearDown(self):
        stt._API_RETRY_AT = self.old_retry

    def test_default_engine_is_deepseek_and_switch_persists(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {}, clear=True):
            os.environ["PI_DESKTOP_STT_STATE"] = str(Path(td) / "stt_engine.txt")
            self.assertEqual(stt.get_engine_preference(), "deepseek")
            self.assertEqual(stt.set_engine_preference("local"), "whisper")
            self.assertEqual(stt.get_engine_preference(), "whisper")
            os.environ["PI_DESKTOP_STT_ENGINE"] = "deepseek"
            self.assertEqual(stt.get_engine_preference(), "deepseek")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(wake.wake_engine_preference(), "whisper")
            os.environ["PI_DESKTOP_WAKE_ENGINE"] = "auto"
            self.assertEqual(wake.wake_engine_preference(), "auto")

    def test_key_resolution_uses_dedicated_profile_then_pi_auth_then_env(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {}, clear=True):
            base = Path(td)
            os.environ["USERPROFILE"] = str(base)
            global_auth = base / ".pi" / "agent" / "auth.json"
            global_auth.parent.mkdir(parents=True)
            global_auth.write_text(json.dumps({"deepseek": {"type": "api_key", "key": "global-fixture"}}))
            agent = base / "PiDesktopCompanion" / "agent"
            with patch.object(stt, "AGENT_DIR", agent):
                # A key stored by `pi auth login deepseek` works out of the box.
                self.assertEqual(stt._deepseek_key(), "global-fixture")
                agent.mkdir(parents=True)
                (agent / "auth.json").write_text(json.dumps({"deepseek": {"type": "api_key", "key": "desktop-fixture"}}))
                # The Desktop-specific sign-in takes precedence over global Pi auth.
                self.assertEqual(stt._deepseek_key(), "desktop-fixture")
                os.environ["DEEPSEEK_API_KEY"] = "env-fixture"
                self.assertEqual(stt._deepseek_key(), "env-fixture")
            global_auth.write_text("{}")
            agent.mkdir(parents=True, exist_ok=True)
            (agent / "auth.json").unlink()
            with patch.object(stt, "AGENT_DIR", agent):
                self.assertEqual(stt._deepseek_key(), "env-fixture")
                del os.environ["DEEPSEEK_API_KEY"]
                self.assertEqual(stt._deepseek_key(), "")

    def test_request_uses_deepseek_asr_endpoint_with_dedicated_key(self):
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def read(self):
                return json.dumps({"text": "hello from fixture\nnext"}).encode()

        def fake_urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            seen["body"] = request.data
            seen["timeout"] = timeout
            return Response()

        with patch.object(stt, "_deepseek_key", return_value="fixture-key"), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            text = stt._transcribe_deepseek(stt._wav_bytes(b"\0\0" * 160))
        self.assertEqual(text, "hello from fixture next")
        self.assertEqual(seen["url"], "https://api.deepseek.com/v1/tools/asr")
        self.assertEqual(seen["auth"], "Bearer fixture-key")
        self.assertEqual(seen["timeout"], 15)
        self.assertIn(b'name="language"\r\n\r\nen', seen["body"])
        self.assertIn(b'filename="speech.wav"', seen["body"])
        self.assertIn(b"RIFF", seen["body"])
        self.assertTrue(seen["body"].rstrip().endswith(b"--"))

    def test_api_failure_falls_back_locally_and_obeys_cooldown(self):
        api_calls = []

        def fail(*_):
            api_calls.append(True)
            raise RuntimeError("offline fixture")

        with patch.object(stt, "get_engine_preference", return_value="deepseek"), \
                patch.object(stt, "_transcribe_deepseek", side_effect=fail), \
                patch.object(stt, "_transcribe_whisper", return_value="local result") as local:
            self.assertEqual(stt.transcribe(b"pcm-one"), "local result")
            self.assertEqual(stt.transcribe(b"pcm-two"), "local result")
        self.assertEqual(len(api_calls), 1)
        self.assertEqual(local.call_count, 2)

    def test_explicit_local_engine_never_calls_cloud_api(self):
        with patch.object(stt, "get_engine_preference", return_value="whisper"), \
                patch.object(stt, "_transcribe_deepseek") as cloud, \
                patch.object(stt, "_transcribe_whisper", return_value="offline fixture") as local:
            self.assertEqual(stt.transcribe(b"pcm"), "offline fixture")
        cloud.assert_not_called()
        local.assert_called_once()

    def test_wake_install_paths_use_isolation_and_voice_tool_helper_files(self):
        root = Path(__file__).resolve().parents[1] / "pi_desktop" / "features" / "voice"
        self.assertTrue((root / "stt.py").is_file())
        self.assertTrue((root / "tool.ts").is_file())
        self.assertNotIn('"PiDesktop"', (root / "stt.py").read_text(encoding="utf-8"))
        self.assertNotIn('"PiDesktop"', (root / "wake.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
