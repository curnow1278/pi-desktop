from __future__ import annotations

import os
import time
import unittest
from pathlib import Path

from pi_desktop.integrations.windows.hotkey import AltSlashListener
from pi_desktop.features.voice.tts import clean_for_speech
from pi_desktop.features.voice.wake import SILENCE_TIMEOUT, StreamResampler, is_cancel, is_wake
from pi_desktop.features.voice.language import model_language, language_label


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class FakeKeys:
    def __init__(self, events):
        self.events = events
        self.i = 0

    def slash_down(self):
        return self.events[self.i][0]

    def alt_down(self):
        return self.events[self.i][1]

    def modified(self):
        return self.events[self.i][1]

    def foreground(self):
        return self.events[self.i][2] if len(self.events[self.i]) > 2 else 1

    def foreground_pid(self):
        return 0

    def escape_down(self):
        return False


class FakeVoiceSession:
    instances = []

    def __init__(self, emit):
        self.emit = emit
        self.started = False
        self.stop_calls = 0
        self.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stop_calls += 1


class ListenerTests(unittest.TestCase):
    def test_poll_fires_once_on_alt_slash(self):
        clock = FakeClock()
        events = []
        keys = FakeKeys([
            (False, True), (True, True), (True, True), (False, True), (False, False),
        ])

        def on_hotkey():
            events.append(clock.now)

        listener = AltSlashListener(on_hotkey, keys=keys, clock=clock)
        for i in range(len(keys.events)):
            keys.i = i
            clock.now = 100.0 + i * 0.05
            listener.poll()
        self.assertEqual(len(events), 1)

    def test_bare_slash_does_not_fire(self):
        clock = FakeClock()
        events = []
        keys = FakeKeys([(False, False), (True, False), (False, False)])
        listener = AltSlashListener(lambda: events.append(1), keys=keys, clock=clock)
        for i in range(len(keys.events)):
            keys.i = i
            clock.now = 100.0 + i * 0.05
            listener.poll()
        self.assertEqual(events, [])


class VoiceHelpersTests(unittest.TestCase):
    def test_wake_variants(self):
        for phrase in ("hey pi", "Hey pie", "hey pea", "hi pi", "HEY PIE", "hey there", "Hi there",
                       "hi dear", "hey deer", "hey their", "Hi pier", "Hey, bye.", "hey buy",
                       "High pie", "Hey, P.I.", "Hi, P I", "I there", "Hey, they're", "Hi, V",
                       "Hi, bee", "hey pee", "hey buddy", "Hi buddy", "Hey, buddy.", "hi bud", "hey budy", "hi body"):
            self.assertTrue(is_wake(phrase), phrase)
        for phrase in ("hey", "pi", "they pie", "hey theorem", "hi thermometer", "I ate a pie",
                       "I dare you", "high five", "hey buddies at work", "hi everybody"):
            self.assertFalse(is_wake(phrase), phrase)

    def test_resampler_preserves_duration(self):
        import numpy as np

        source, target = 44100, 16000
        resampler = StreamResampler(source, target)
        chunks = [np.sin(np.arange(4410) / 10).astype(np.int16) for _ in range(10)]
        out = b"".join(resampler.process(chunk).tobytes() for chunk in chunks)
        samples = len(out) // 2
        self.assertAlmostEqual(samples / target, 1.0, delta=0.02)

    def test_cancel_phrases(self):
        for phrase in ("cancel", "Stop", "never mind", "stop listening", "取消", "算了", "停止。"):
            self.assertTrue(is_cancel(phrase), phrase)
        for phrase in ("cancelled the meeting", "do not stop", "history", "取消明天的闹钟"):
            self.assertFalse(is_cancel(phrase), phrase)

    def test_porcupine_config_selection(self):
        import tempfile
        from pi_desktop.features.voice.wake import porcupine_config

        keys = ["PICOVOICE_ACCESS_KEY", "PI_DESKTOP_PICOVOICE_KEY_PATH", "PI_DESKTOP_PORCUPINE_KEYWORD_PATH", "PI_DESKTOP_PORCUPINE_KEYWORD"]
        old = {k: os.environ.get(k) for k in keys}
        try:
            for k in keys:
                os.environ.pop(k, None)
            self.assertIsNone(porcupine_config())  # no key -> fallback
            with tempfile.TemporaryDirectory() as td:
                key_file = Path(td) / "picovoice_key.txt"
                key_file.write_text("test-key", encoding="utf-8")
                ppn = Path(td) / "hey_pi_windows.ppn"
                ppn.write_bytes(b"dummy")
                os.environ["PI_DESKTOP_PICOVOICE_KEY_PATH"] = str(key_file)
                os.environ["PI_DESKTOP_PORCUPINE_KEYWORD_PATH"] = str(ppn)
                cfg = porcupine_config()
                self.assertIsNotNone(cfg)
                self.assertEqual(cfg[0], "test-key")
                self.assertEqual(cfg[1], [str(ppn)])
                self.assertEqual(cfg[2], [])
                os.environ["PI_DESKTOP_PORCUPINE_KEYWORD_PATH"] = ""
                os.environ["PI_DESKTOP_PORCUPINE_KEYWORD"] = "jarvis"
                cfg2 = porcupine_config()
                # Only if no default custom .ppn exists locally does builtin win.
                if cfg2 and not cfg2[1]:
                    self.assertEqual(cfg2[2], ["jarvis"])
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_voice_session_uses_one_minute_silence_timeout(self):
        self.assertEqual(SILENCE_TIMEOUT, 60.0)

    def test_keyboard_layout_maps_to_recognition_language(self):
        self.assertEqual(model_language(0x0409), "en")
        self.assertEqual(model_language(0x0804), "zh")
        self.assertEqual(model_language(0x0404), "zh")  # zh-TW shares the Mandarin model
        self.assertEqual(model_language(0x040C), "en")  # unknown falls back safely
        self.assertEqual(language_label("zh"), "中文")

    def test_tts_strips_markdown_and_links(self):
        clean = clean_for_speech("**Done** — [link](https://example.com) `code`")
        self.assertNotIn("*", clean)
        self.assertNotIn("https", clean)
        self.assertIn("Done", clean)

    def test_tts_is_off_by_default(self):
        from pi_desktop.features.voice import tts

        old = os.environ.pop("PI_DESKTOP_TTS", None)
        try:
            self.assertFalse(tts.enabled())
        finally:
            if old is not None:
                os.environ["PI_DESKTOP_TTS"] = old


class AssistantCommandTests(unittest.TestCase):
    def test_rpc_and_tui_commands_are_distinct_and_isolated(self):
        from unittest.mock import patch
        from pi_desktop.integrations.pi import rpc as assistant

        sid = assistant.new_session_id()
        self.assertNotEqual(sid, assistant.new_session_id())
        prefs = {"provider": "example", "model": "vendor/model:latest", "thinking": "low"}
        with patch.object(assistant, "pi_command", return_value=["node", "pi.js"]):
            rpc = assistant.rpc_command(sid, prefs)
            tui = assistant.tui_command(sid, prefs)
        self.assertEqual(rpc, tui + ["--mode", "rpc"])
        self.assertIn(sid, rpc)
        self.assertEqual(rpc[rpc.index("--provider") + 1], "example")
        self.assertEqual(rpc[rpc.index("--model") + 1], "vendor/model:latest")
        for flag in ("--no-approve", "--no-extensions", "--no-mcp", "--no-context-files", "--offline"):
            self.assertIn(flag, rpc)
        prompt = rpc[rpc.index("--append-system-prompt") + 1]
        for term in ("desktop_reminders", "desktop_diary", "Pi Desktop", "one JSONL file per session", sid):
            self.assertIn(term, prompt)
        self.assertNotIn(str(assistant.SESSION_DIR), prompt)
        self.assertIn(str(assistant.DESKTOP_EXTENSION), rpc)

    def test_tool_activity_labels(self):
        from pi_desktop.integrations.pi.rpc import tool_activity

        self.assertEqual(tool_activity("read", {"path": "src/main.py"}), ("Reading", "main.py"))
        self.assertEqual(tool_activity("edit", {"path": "a/b.ts"}), ("Editing", "b.ts"))
        self.assertEqual(tool_activity("grep", {"pattern": "TODO"}), ("Grepping", "TODO"))
        self.assertEqual(tool_activity("bash", {"command": "ls -la\necho hi"})[0], "Running command")
        self.assertEqual(tool_activity("desktop_reminders", {"action": "list"})[0], "Checking reminders")

    def test_extract_assistant_text(self):
        from pi_desktop.integrations.pi.rpc import assistant_text

        self.assertEqual(assistant_text({"content": "  hi  "}), "hi")
        self.assertEqual(
            assistant_text({"content": [{"type": "toolCall", "name": "x"}, {"type": "text", "text": "Done"}]}),
            "Done",
        )

    def test_abort_sends_clear_queue_then_abort(self):
        import io
        import json
        from pi_desktop.integrations.pi import rpc as assistant

        events = []
        app = assistant.Assistant(events.append)

        class FakeProc:
            def __init__(self):
                self.stdin = io.BytesIO()

            def poll(self):
                return None

        proc = FakeProc()
        app.proc = proc
        app.ready = True
        app.busy = True
        app.abort()
        lines = [json.loads(raw) for raw in proc.stdin.getvalue().decode().splitlines() if raw.strip()]
        self.assertEqual([item["type"] for item in lines], ["clear_queue", "abort"])

        # Cleared queued text is returned to the input box.
        app._handle_response({
            "type": "response", "command": "clear_queue", "success": True,
            "data": {"steering": ["first"], "followUp": ["later"]},
        }, proc)
        restored = [e for e in events if e.get("type") == "restore_input"]
        self.assertEqual(restored[-1]["text"], "first\nlater")

    def test_busy_prompt_interrupts_instead_of_queueing(self):
        import io
        import json
        from pi_desktop.integrations.pi import rpc as assistant

        events = []
        app = assistant.Assistant(events.append)

        class FakeProc:
            def __init__(self):
                self.stdin = io.BytesIO()

            def poll(self):
                return None

        proc = FakeProc()
        app.proc = proc
        app.ready = True
        app.busy = True
        app.prompt("first part")
        app.prompt("second part")
        app.prompt("third part")
        lines = [json.loads(raw) for raw in proc.stdin.getvalue().decode().splitlines() if raw.strip()]
        # First interruption clears any queue and aborts once; later prompts
        # replace the pending instruction instead of stacking or re-aborting.
        self.assertEqual([item["type"] for item in lines], ["clear_queue", "abort"])
        self.assertEqual(app._interrupt_text, "third part")
        self.assertFalse(any(e.get("type") == "steering" for e in events))

        # Once the abort settles, only the newest instruction is submitted as
        # one normal fresh prompt (no steering behavior, nothing stacked).
        proc.stdin = io.BytesIO()
        app._handle_response({"type": "response", "command": "abort", "success": True}, proc)
        lines = [json.loads(raw) for raw in proc.stdin.getvalue().decode().splitlines() if raw.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["type"], "prompt")
        self.assertEqual(lines[0]["message"], "third part")
        self.assertNotIn("streamingBehavior", lines[0])
        self.assertIsNone(app._interrupt_text)
        self.assertTrue(app.busy)
        self.assertEqual(events[-1], {"type": "state", "state": "thinking"})

    def test_abort_restores_pending_interruption_to_input(self):
        import io
        import json
        from pi_desktop.integrations.pi import rpc as assistant

        events = []
        app = assistant.Assistant(events.append)

        class FakeProc:
            def __init__(self):
                self.stdin = io.BytesIO()

            def poll(self):
                return None

        proc = FakeProc()
        app.proc = proc
        app.ready = True
        app.busy = True
        app.prompt("change direction")
        proc.stdin = io.BytesIO()
        app.abort()
        restored = [e for e in events if e.get("type") == "restore_input"]
        self.assertEqual(restored[-1]["text"], "change direction")
        self.assertIsNone(app._interrupt_text)
        lines = [json.loads(raw) for raw in proc.stdin.getvalue().decode().splitlines() if raw.strip()]
        self.assertEqual([item["type"] for item in lines], ["clear_queue", "abort"])

class MascotUiTests(unittest.TestCase):
    def test_renders_all_states_without_voice(self):
        if os.environ.get("CI") == "1":
            self.skipTest("Tk display not guaranteed on CI")
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False)
            app.listener.keys = FakeKeys([(False, False, 1)] * 10)
            for state in ("idle", "listening", "thinking", "speaking"):
                app.state = state
                app.phase = 1.0
                app.caption = "Hello from Pi"
                app._render()
                self.assertGreater(len(app.canvas.find_all()), 0)
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_end_prompt_command_phrases(self):
        from pi_desktop.features.chat.mascot import strip_end_prompt_command

        cases = {
            "what is on today send": "what is on today",
            "what is on today send it.": "what is on today",
            "what is on today, that's all.": "what is on today",
            "what is on today that is it!": "what is on today",
            "what is on today tell me now": "what is on today",
            "what is on today right now": "what is on today",
            "what is on today right now.": "what is on today",
            "what is on today, right now!": "what is on today",
            "what is on today go ahead.": "what is on today",
            "what is on today submit": "what is on today",
            "what is on today end prompt": "what is on today",
            "what is on today thanks": "what is on today",
            "what is on today thanks!": "what is on today",
            "what is on today thank you": "what is on today",
            "what is on today let's go": "what is on today",
            "what is on today lets go!": "what is on today",
            "what is on today continue": "what is on today",
            "what is on today continue please.": "what is on today",
            "what is on today let's continue": "what is on today",
            "what is on today lets continue!": "what is on today",
            "what is on today end of prompt": "what is on today",
            "what is on today, end of prompt.": "what is on today",
            "what is on today that's the end of the prompt": "what is on today",
            "what is on today the end of the prompt": "what is on today",
            "what is on today this is the end of my prompt": "what is on today",
            "what is on today finished": "what is on today",
            "what is on today finished my prompt": "what is on today",
            "what is on today I'm done": "what is on today",
            "what is on today done talking": "what is on today",
        }
        for raw, expected in cases.items():
            cleaned, triggered = strip_end_prompt_command(raw)
            self.assertTrue(triggered, raw)
            self.assertEqual(cleaned, expected, raw)
        for raw in ("the sender", "please send this later", "what is on today", "continuous integration",
                    "what is the end of the story"):
            cleaned, triggered = strip_end_prompt_command(raw)
            self.assertFalse(triggered, raw)
            self.assertEqual(cleaned, raw)

    def test_winh_session_and_history_command(self):
        import tkinter as tk
        from unittest.mock import patch
        from pi_desktop.features.chat import mascot

        FakeVoiceSession.instances = []
        root = tk.Tk()
        commands = []
        histories = []
        sends = []
        stops = []
        try:
            root.withdraw()
            patcher = patch.object(mascot, "VoiceSession", FakeVoiceSession)
            patcher.start()
            self.addCleanup(patcher.stop)
            app = mascot.Mascot(root, use_voice=False, capture_enabled=True, long_input_enabled=False,
                                on_command=commands.append,
                                on_history=lambda: histories.append(True),
                                winh_send=lambda: (sends.append(True) or True),
                                winh_stop=lambda: (stops.append(True) or True))
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)

            def insert_text(value):
                app.input_entry.insert("1.0", value)
                app.last_input_text = value
                app.last_input_change = time.monotonic() - 2.0

            # // in idle starts the STT session; Windows Voice Typing is unused.
            app.inbox.put({"type": "summon"})
            app._drain()
            self.assertTrue(app.winh_active)
            self.assertIsNotNone(app.input_entry)
            if app.input_window is not None:
                app.input_window.withdraw()
            app._stt_on()
            self.assertEqual(len(FakeVoiceSession.instances), 1)
            self.assertTrue(app.stt.started)
            self.assertEqual(sends, [])
            self.assertEqual(stops, [])
            self.assertEqual(app.state, "listening")

            # Non-punctuation text waits 3 seconds; 2 s is not enough.
            insert_text("what is on today")
            app._check_winh()  # registers change, returns on change tick
            app.last_input_change = time.monotonic() - 2.0
            app._check_winh()
            self.assertEqual(commands, [])
            app.last_input_change = time.monotonic() - 3.1
            app._check_winh()
            self.assertEqual(commands, ["what is on today"])
            self.assertEqual(app._input_text(), "")
            self.assertEqual(app.state, "thinking")
            self.assertTrue(app.winh_active)

            # Assistant completes; active voice session keeps listening.
            app.inbox.put({"type": "state", "state": "idle"})
            app._drain()
            self.assertEqual(app.state, "listening")
            # Explicit end-of-prompt phrase sends immediately and strips phrase.
            insert_text("and tomorrow send it")
            app._check_winh()  # registers change
            app._check_winh()
            self.assertEqual(commands, ["what is on today", "and tomorrow"])
            self.assertTrue(app.winh_active)

            # // only turns listening on; while active it reuses the STT session.
            app.inbox.put({"type": "summon"})
            app._drain()
            app._stt_on()
            self.assertTrue(app.winh_active)
            self.assertEqual(len(FakeVoiceSession.instances), 1)
            # Esc stops the microphone session without toggling Windows dictation.
            app._cancel_from_escape()
            self.assertFalse(app.winh_active)
            self.assertEqual(app.state, "idle")
            self.assertEqual(len(FakeVoiceSession.instances), 1)
            self.assertEqual(FakeVoiceSession.instances[0].stop_calls, 1)
            self.assertEqual(sends, [])
            self.assertEqual(stops, [])

            # Start again; voice command "open history" stops STT then opens history.
            app.inbox.put({"type": "wake"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._stt_on()
            insert_text("open history")
            app._check_winh()
            app.last_input_change = time.monotonic() - 4.1
            app._check_winh()
            self.assertEqual(histories, [True])
            self.assertFalse(app.winh_active)

            # Start again; cancel words discard and close the session.
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._stt_on()
            insert_text("cancel")
            app._check_winh()
            app.last_input_change = time.monotonic() - 4.1
            app._check_winh()
            self.assertFalse(app.winh_active)
            self.assertEqual(commands, ["what is on today", "and tomorrow"])

            # Silence timeout (60 s) closes the session, but bot thinking time
            # does not count toward the silence timer.
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._stt_on()
            insert_text("a task")
            app._check_winh()
            app.last_input_change = time.monotonic() - 4.1
            app._check_winh()
            self.assertTrue(app.assistant_busy)
            app.last_input_activity = time.monotonic() - 120.0
            app._check_winh()
            self.assertTrue(app.winh_active)  # thinking time excluded
            app.inbox.put({"type": "state", "state": "idle"})
            app._drain()
            self.assertFalse(app.assistant_busy)
            app.last_input_activity = time.monotonic() - 61.0
            app._check_winh()
            self.assertFalse(app.winh_active)

            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_hide_ends_session_and_capture_is_opt_in(self):
        import tkinter as tk
        from unittest.mock import patch
        from pi_desktop.features.chat import mascot

        FakeVoiceSession.instances = []
        root = tk.Tk()
        sends = []
        stops = []
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=False,
                                winh_send=lambda: (sends.append(True) or True),
                                winh_stop=lambda: (stops.append(True) or True))
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)
            app.inbox.put({"type": "summon"})
            app._drain()
            self.assertFalse(app.winh_active)
            self.assertEqual(sends, [])
            self.assertEqual(stops, [])
            app.closed = True
            app.shutdown()

            root2 = tk.Tk()
            try:
                root2.withdraw()
                app2 = mascot.Mascot(root2, use_voice=False, capture_enabled=True,
                                     winh_send=lambda: (sends.append(True) or True),
                                     winh_stop=lambda: (stops.append(True) or True))
                app2.listener.keys = FakeKeys([(False, False, 1)] * 20)
                app2.inbox.put({"type": "summon"})
                app2._drain()
                if app2.input_window is not None:
                    app2.input_window.withdraw()
                with patch.object(mascot, "VoiceSession", FakeVoiceSession):
                    app2._stt_on()
                    self.assertTrue(app2.winh_active)
                    app2.hide()
                    self.assertFalse(app2.winh_active)
                    self.assertTrue(app2.hidden)
                    self.assertEqual(len(FakeVoiceSession.instances), 1)
                    self.assertTrue(FakeVoiceSession.instances[0].started)
                    self.assertEqual(FakeVoiceSession.instances[0].stop_calls, 1)
                    self.assertEqual(sends, [])
                    self.assertEqual(stops, [])
                app2.closed = True
                app2.shutdown()
            finally:
                try:
                    root2.destroy()
                except Exception:
                    pass
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_capture_toggle_persists_and_earmuff_renders(self):
        import tempfile
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        old_env = os.environ.pop("PI_DESKTOP_VOICE_CAPTURE", None)
        with tempfile.TemporaryDirectory() as td:
            state = os.path.join(td, "voice_capture.txt")
            os.environ["PI_DESKTOP_CAPTURE_STATE"] = state
            try:
                root = tk.Tk()
                try:
                    root.withdraw()
                    app = mascot.Mascot(root, use_voice=False)
                    self.assertFalse(app.capture_enabled)  # default off
                    app.state = "idle"
                    app._render()
                    self.assertTrue(app.canvas.find_withtag("earmuff"))
                    app.toggle_capture()
                    self.assertTrue(app.capture_enabled)
                    self.assertEqual(Path(state).read_text(encoding="utf-8").strip(), "1")
                    app._render()
                    self.assertFalse(app.canvas.find_withtag("earmuff"))
                    app.toggle_capture()
                    self.assertFalse(app.capture_enabled)
                    self.assertEqual(Path(state).read_text(encoding="utf-8").strip(), "0")
                    app._render()
                    self.assertTrue(app.canvas.find_withtag("earmuff"))
                    app.closed = True
                    app.shutdown()
                finally:
                    try:
                        root.destroy()
                    except Exception:
                        pass
            finally:
                os.environ.pop("PI_DESKTOP_CAPTURE_STATE", None)
                if old_env is not None:
                    os.environ["PI_DESKTOP_VOICE_CAPTURE"] = old_env

    def test_long_input_mode_toggle_persistence_and_behavior(self):
        import tempfile
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        old_env = {k: os.environ.get(k) for k in ("PI_DESKTOP_LONG_INPUT", "PI_DESKTOP_LONG_INPUT_STATE")}
        for key in old_env:
            os.environ.pop(key, None)
        with tempfile.TemporaryDirectory() as td:
            state = os.path.join(td, "long_input.txt")
            os.environ["PI_DESKTOP_LONG_INPUT_STATE"] = state
            try:
                root = tk.Tk()
                commands = []
                sends = []
                stops = []
                try:
                    root.withdraw()
                    app = mascot.Mascot(
                        root, use_voice=False, capture_enabled=True,
                        on_command=commands.append,
                        winh_send=lambda: (sends.append(True) or True),
                        winh_stop=lambda: (stops.append(True) or True),
                    )
                    app.listener.keys = FakeKeys([(False, False, 1)] * 30)
                    self.assertFalse(app.long_input_enabled)  # default off
                    menu = app._build_menu()
                    labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)
                              if menu.type(i) != "separator"]
                    self.assertIn("Enable long input mode", labels)

                    app.toggle_long_input()
                    self.assertTrue(app.long_input_enabled)
                    self.assertEqual(Path(state).read_text(encoding="utf-8").strip(), "1")
                    menu = app._build_menu()
                    labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)
                              if menu.type(i) != "separator"]
                    self.assertIn("Disable long input mode", labels)

                    # Start a session: long mode shows a taller input box.
                    app.inbox.put({"type": "summon"})
                    app._drain()
                    if app.input_window is not None:
                        app.input_window.withdraw()
                    app._winh_on()
                    app._winh_start()
                    self.assertTrue(app.winh_active)
                    self.assertEqual(app.input_lines, mascot.LONG_INPUT_MIN_LINES)

                    # Long mode allows a much taller multiline input box.
                    app.input_entry.insert("1.0", "\n".join(f"line {i}" for i in range(15)))
                    app._check_winh()
                    self.assertGreater(app.input_lines, mascot.INPUT_MAX_LINES)

                    def set_text(value, idle=10.0):
                        app.input_entry.delete("1.0", "end")
                        app.input_entry.insert("1.0", value)
                        app.last_input_text = value
                        app.last_input_change = time.monotonic() - idle
                        app._check_winh()

                    # Punctuation and long pauses do not auto-send in long mode.
                    set_text("a long first part.")
                    self.assertEqual(commands, [])
                    self.assertTrue(app.winh_active)

                    # Explicit end-of-prompt phrase still commits and strips.
                    set_text("and the second part send")
                    self.assertEqual(commands, ["and the second part"])
                    self.assertEqual(app._input_text(), "")
                    self.assertTrue(app.winh_active)

                    # Enter (direct _commit_input) commits accumulated text without
                    # waiting for any silence timer.
                    app.inbox.put({"type": "state", "state": "idle"})
                    app._drain()
                    set_text("manual enter line.")
                    self.assertEqual(commands, ["and the second part"])
                    app._commit_input()
                    self.assertEqual(commands, ["and the second part", "manual enter line."])
                    self.assertTrue(app.winh_active)

                    # Long mode keeps the session alive past the normal 60 s
                    # timeout but still closes after a 5-minute dictation gap.
                    app.inbox.put({"type": "state", "state": "idle"})
                    app._drain()
                    app.input_entry.delete("1.0", "end")
                    app.last_input_text = ""
                    app.last_input_activity = time.monotonic() - 61.0
                    app._check_winh()
                    self.assertTrue(app.winh_active)
                    app.last_input_activity = time.monotonic() - (mascot.LONG_INPUT_IDLE_TIMEOUT + 1.0)
                    app._check_winh()
                    self.assertFalse(app.winh_active)

                    # Toggling off persists; env override wins over the file.
                    app.toggle_long_input()
                    self.assertFalse(app.long_input_enabled)
                    self.assertEqual(Path(state).read_text(encoding="utf-8").strip(), "0")
                    os.environ["PI_DESKTOP_LONG_INPUT"] = "1"
                    self.assertTrue(mascot._load_long_input_default())
                    os.environ["PI_DESKTOP_LONG_INPUT"] = "0"
                    self.assertFalse(mascot._load_long_input_default())
                    os.environ.pop("PI_DESKTOP_LONG_INPUT", None)

                    app.closed = True
                    app.shutdown()
                finally:
                    try:
                        root.destroy()
                    except Exception:
                        pass
            finally:
                for key, value in old_env.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_escape_stops_session_without_toggling_winh_back_on(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        FakeVoiceSession.instances = []
        original = mascot.VoiceSession
        mascot.VoiceSession = FakeVoiceSession
        self.addCleanup(setattr, mascot, "VoiceSession", original)
        root = tk.Tk()
        sends = []
        stops = []
        commands = []
        try:
            root.withdraw()
            app = mascot.Mascot(
                root, use_voice=False, capture_enabled=True,
                on_command=commands.append,
                winh_send=lambda: (sends.append(True) or True),
                winh_stop=lambda: (stops.append(True) or True),
            )
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._stt_on()
            self.assertEqual(len(FakeVoiceSession.instances), 1)
            self.assertTrue(FakeVoiceSession.instances[0].started)
            app._cancel_from_escape()
            self.assertFalse(app.winh_active)
            self.assertEqual(FakeVoiceSession.instances[0].stop_calls, 1)
            # Esc stops recording; Windows Voice Typing is never invoked.
            self.assertEqual(sends, [])
            self.assertEqual(stops, [])
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_markdown_toggle_and_larger_font(self):
        import tempfile
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        old_env = os.environ.pop("PI_DESKTOP_MARKDOWN", None)
        with tempfile.TemporaryDirectory() as td:
            state = os.path.join(td, "markdown_render.txt")
            os.environ["PI_DESKTOP_MARKDOWN_STATE"] = state
            try:
                root = tk.Tk()
                try:
                    root.withdraw()
                    app = mascot.Mascot(root, use_voice=False, capture_enabled=False)
                    self.assertTrue(app.markdown_enabled)  # default on
                    self.assertEqual(app._md_font().cget("size"), 12)
                    app.set_caption("**bold** and `code`", 60)
                    app._ensure_markdown_layout()
                    self.assertNotIn("**", " ".join(app._bubble_lines()))
                    app.toggle_markdown()
                    self.assertFalse(app.markdown_enabled)
                    self.assertEqual(Path(state).read_text(encoding="utf-8").strip(), "0")
                    app._ensure_markdown_layout()
                    self.assertIn("**bold** and `code`", " ".join(app._bubble_lines()))
                    app.toggle_markdown()
                    self.assertTrue(app.markdown_enabled)
                    app._ensure_markdown_layout()
                    self.assertNotIn("**", " ".join(app._bubble_lines()))
                    app.closed = True
                    app.shutdown()
                finally:
                    try:
                        root.destroy()
                    except Exception:
                        pass
            finally:
                os.environ.pop("PI_DESKTOP_MARKDOWN_STATE", None)
                if old_env is not None:
                    os.environ["PI_DESKTOP_MARKDOWN"] = old_env

    def test_latex_and_dynamic_output_width(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        self.assertEqual(mascot.latex_to_unicode(r"\frac{a}{b}"), "a/b")
        self.assertEqual(mascot.latex_to_unicode(r"x^2 + \alpha \le \beta"), "x² + α ≤ β")
        self.assertEqual(mascot.latex_to_unicode(r"\sqrt{x}"), "√(x)")
        self.assertEqual(
            mascot.latex_to_unicode(r"y(t) = \mathcal{F}^{-1}\{H(\omega)F(\omega)\} = (h * f)(t)"),
            "y(t) = F⁻¹{H(ω)F(ω)} = (h * f)(t)",
        )
        self.assertEqual(mascot.latex_to_unicode(r"\mathbb{R}^n"), "ℝⁿ")
        # accents and fractions no longer leak raw LaTeX or "hat u"-style noise
        self.assertEqual(mascot.latex_to_unicode(r"\hat u_t = -\alpha\xi^2 \hat u"), "ûₜ = -αξ² û")
        self.assertEqual(
            mascot.latex_to_unicode(r"G_t(x)=\frac{1}{\sqrt{4\pi\alpha t}}e^{-x^2/(4\alpha t)}"),
            "Gₜ(x)=1/√(4πα t)e^(-x²/(4α t))",
        )
        # scripts come back as pieces so the bubble can raise/lower them
        self.assertEqual(
            mascot.latex_to_pieces(r"e^{-\alpha\xi^2 t}"),
            [("e", 0), ("-αξ² t", 1)],
        )
        parsed = mascot.parse_markdown_inline(r"Inline $x^2 + \alpha$ math")
        self.assertEqual("".join(t for t, _ in parsed), "Inline x2 + α math")
        self.assertTrue(any("math" in styles for _, styles in parsed))
        self.assertTrue(any("sup" in styles for _, styles in parsed))

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=False)
            app.set_caption(
                "The denominator is the **transfer function** $H(\\omega)$; not the input $f(t)$.\n\n"
                "Inline $x^2 + \\alpha$ math\n\n$$\\frac{a}{b}$$", 60,
            )
            app._ensure_markdown_layout()
            text = " ".join(app._bubble_lines())
            self.assertIn("x2 + α", text)
            self.assertIn("a/b", text)
            self.assertIn("the transfer function", text)
            self.assertNotIn("thetransfer", text)
            all_text = " ".join("".join(seg[0] for seg in row["segments"]) for row in app._md_rows)
            self.assertIn("H(ω);", all_text)
            self.assertIn("f(t).", all_text)
            self.assertEqual(mascot.parse_markdown_inline("the **transfer function** $H(\\omega)$")[0][0], "the ")
            self.assertNotIn("\\frac", text)
            self.assertTrue(any(row.get("center") for row in app._md_rows))
            app._render()
            self.assertGreater(len(app.canvas.find_all()), 0)

            # Short output stays at default width; long output doubles it.
            app.set_caption("short reply", 60)
            app._resize_window_to_content()
            self.assertEqual(app.window_w, mascot.CANVAS_W)
            long_caption = " ".join(f"word{i}" for i in range(250))
            app.set_caption(long_caption, 60)
            app._resize_window_to_content()
            self.assertEqual(app.window_w, mascot.CANVAS_W_MAX)
            self.assertGreater(app._sprite_center_x(), mascot.CANVAS_W // 2)
            app._render()
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_markdown_output_rendering(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        spans = mascot.parse_markdown_inline("**bold** and *italic* and `code` and [link](https://example.com)")
        self.assertEqual("".join(t for t, _ in spans), "bold and italic and code and link")
        self.assertTrue(any("bold" in styles for _, styles in spans))
        self.assertTrue(any("code" in styles for _, styles in spans))
        self.assertTrue(any("link" in styles for _, styles in spans))

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False)
            md = "# Title\n\n**bold** and *italic* and `code` and [link](https://x)\n\n- one\n- two\n\n```python\nprint(1)\n```"
            app.set_caption(md, 60)
            app._ensure_markdown_layout()
            text = "\n".join(app._bubble_lines())
            for expected in ("Title", "bold", "italic", "code", "link", "one", "two", "print(1)"):
                self.assertIn(expected, text)
            self.assertNotIn("**", text)
            self.assertNotIn("](https", text)
            self.assertTrue(any(row.get("code") for row in app._md_rows))
            app._render()
            self.assertGreater(len(app.canvas.find_all()), 0)
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_cloud_activity_and_idle_clears_activity(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        try:
            root.withdraw()
            sends = []
            stops = []
            app = mascot.Mascot(
                root, use_voice=False, capture_enabled=True,
                winh_send=lambda: (sends.append(True) or True),
                winh_stop=lambda: (stops.append(True) or True),
            )
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._winh_on()
            app._winh_start()

            # Thinking cloud shows at most the latest 5 lines.
            thought = " ".join(f"thought{i}" for i in range(90))
            app.inbox.put({"type": "activity", "kind": "thinking", "text": thought})
            app.inbox.put({"type": "state", "state": "thinking"})
            app._drain()
            app._render()
            self.assertEqual(app.activity_kind, "thinking")
            lines = app._thinking_lines()
            self.assertLessEqual(len(lines), 5)
            self.assertIn("thought89", " ".join(lines))
            self.assertTrue(app.canvas.find_withtag("activity"))
            # All displayed cloud text fits inside the dynamic cloud's interior.
            self.assertIsNotNone(app._cloud_rect)
            x0, cloud_top, x1, cloud_bottom = app._cloud_rect
            for item in app.canvas.find_withtag("activity"):
                if app.canvas.type(item) != "text":
                    continue
                b = app.canvas.bbox(item)
                self.assertGreaterEqual(b[0], x0 + 12)
                self.assertLessEqual(b[2], x1 - 12)
                self.assertGreaterEqual(b[1], cloud_top)
                self.assertLessEqual(b[3], cloud_bottom)

            # Text compatibility: CJK, emoji and over-long tokens stay inside the
            # inner text width, and a wide cloud widens the window to fit.
            mixed = (
                "先把需求拆成小块再逐个验证，"
                "then verify each step \U0001F9EA "
                + "x" * 200
            )
            app.inbox.put({"type": "activity", "kind": "thinking", "text": mixed})
            app._drain()
            app._render()
            font = app._md_font(size=mascot.CLOUD_TEXT_SIZE)
            inner = mascot.CLOUD_MAX_W - 2 * mascot.CLOUD_PAD_X
            cjk_lines = app._thinking_lines()
            self.assertLessEqual(len(cjk_lines), 5)
            for line in cjk_lines:
                self.assertLessEqual(font.measure(line), inner + 1)
            self.assertGreaterEqual(app.window_w, int(app._cloud_rect[2] - app._cloud_rect[0]) + 8)
            self.assertLessEqual(app._cloud_rect[2], app.window_w - 3)
            self.assertLessEqual(app._cloud_rect[0], app.window_w - mascot.CANVAS_W // 2)

            # Tool activity label/details and tool animation.
            app.inbox.put({"type": "activity", "kind": "tool", "label": "Grepping", "detail": "TODO"})
            app._drain()
            app._render()
            self.assertEqual(app.activity_kind, "tool")
            self.assertEqual(app.tool_label, "Grepping")
            self.assertTrue(app.canvas.find_withtag("activity"))

            # Idle clears activity.
            app.inbox.put({"type": "state", "state": "idle"})
            app._drain()
            self.assertIsNone(app.activity_kind)
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_voice_config_commands(self):
        import tempfile
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        old_env = {k: os.environ.get(k) for k in (
            "PI_DESKTOP_LONG_INPUT_STATE", "PI_DESKTOP_MARKDOWN_STATE", "PI_DESKTOP_CAPTURE_STATE")}
        for key in old_env:
            os.environ.pop(key, None)
        with tempfile.TemporaryDirectory() as td:
            os.environ["PI_DESKTOP_LONG_INPUT_STATE"] = os.path.join(td, "long_input.txt")
            os.environ["PI_DESKTOP_MARKDOWN_STATE"] = os.path.join(td, "markdown.txt")
            os.environ["PI_DESKTOP_CAPTURE_STATE"] = os.path.join(td, "capture.txt")
            root = tk.Tk()
            commands = []
            chosen_models = []
            chosen_thinking = []
            try:
                root.withdraw()
                app = mascot.Mascot(
                    root, use_voice=False, capture_enabled=True, markdown_enabled=True,
                    long_input_enabled=False,
                    on_command=commands.append,
                    on_set_model=lambda p, m: chosen_models.append((p, m)),
                    on_set_thinking=lambda lv: chosen_thinking.append(lv),
                )
                app.listener.keys = FakeKeys([(False, False, 1)] * 30)
                app.inbox.put({
                    "type": "settings",
                    "model": {"provider": "deepseek", "id": "deepseek-flash", "name": "DeepSeek Flash"},
                    "models": [
                        {"provider": "deepseek", "id": "deepseek-flash", "name": "DeepSeek Flash"},
                        {"provider": "deepseek", "id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
                    ],
                    "thinking": "low",
                    "levels": ["off", "low", "high", "max"],
                })
                app._drain()

                # Long input commands toggle and persist without reaching the assistant.
                app._commit_input("switch to long input mode")
                self.assertTrue(app.long_input_enabled)
                app._commit_input("turn off long input")
                self.assertFalse(app.long_input_enabled)
                app._commit_input("normal input mode")
                self.assertFalse(app.long_input_enabled)

                # Model switching by spoken name, including the short fallback.
                app._commit_input("change the model to DeepSeek V4 Pro")
                self.assertEqual(chosen_models, [("deepseek", "deepseek-v4-pro")])
                app.inbox.put({"type": "settings", "model": {"provider": "deepseek", "id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"}})
                app._drain()
                app._commit_input("switch to deepseek flash")
                self.assertEqual(chosen_models[-1], ("deepseek", "deepseek-flash"))
                app.inbox.put({"type": "settings", "model": {"provider": "deepseek", "id": "deepseek-flash", "name": "DeepSeek Flash"}})
                app._drain()

                # Ambiguous and unknown names stay local and show the options.
                app._commit_input("change model to deepseek")
                self.assertIn("Which model?", app.caption)
                app._commit_input("switch model to gpt 5")
                self.assertIn("No model matches", app.caption)
                self.assertEqual(len(chosen_models), 2)

                # Thinking level changes and capability validation.
                app._commit_input("set thinking to high")
                self.assertEqual(chosen_thinking, ["high"])
                app._commit_input("change thinking to medium")
                self.assertIn("isn't available", app.caption)
                self.assertEqual(chosen_thinking, ["high"])
                app._commit_input("turn off thinking")
                self.assertEqual(chosen_thinking[-1], "off")
                app._commit_input("think harder")
                self.assertEqual(chosen_thinking[-1], "high")

                # Markdown and voice capture toggles.
                app._commit_input("turn off markdown rendering")
                self.assertFalse(app.markdown_enabled)
                app._commit_input("enable markdown")
                self.assertTrue(app.markdown_enabled)
                app._commit_input("disable voice capture")
                self.assertFalse(app.capture_enabled)
                app._commit_input("enable voice capture")
                self.assertTrue(app.capture_enabled)

                # Status query reads current settings locally.
                app._commit_input("what are your settings")
                self.assertIn("Model: DeepSeek Flash", app.caption)
                self.assertIn("Thinking: low", app.caption)
                app._commit_input("show model list")
                self.assertIn("Available models:", app.caption)

                # Chinese commands work too.
                app._commit_input("切换到长输入模式")
                self.assertTrue(app.long_input_enabled)
                app._commit_input("把模型换成 deepseek flash")
                self.assertEqual(chosen_models[-1], ("deepseek", "deepseek-flash"))
                app._commit_input("思考调到高")
                self.assertEqual(chosen_thinking[-1], "high")

                # Ordinary sentences still go to the assistant.
                app._commit_input("change the model of my car")
                app._commit_input("thinking about this")
                self.assertEqual(commands, ["change the model of my car", "thinking about this"])

                # Direct parser check for commands with leading wake/polite words.
                self.assertEqual(mascot.parse_config_command("Hey Pi, can you please switch to long input mode?"),
                                 {"setting": "long_input", "value": True})

                app.closed = True
                app.shutdown()
            finally:
                try:
                    root.destroy()
                except Exception:
                    pass
                for key, value in old_env.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_bot_lifecycle_commands(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        calls = []
        try:
            root.withdraw()
            app = mascot.Mascot(
                root, use_voice=False, capture_enabled=False,
                on_duplicate=lambda: calls.append("dup") or True,
                on_restart=lambda: calls.append("restart") or True,
                on_quit=lambda fast=False: calls.append(("quit", fast)),
            )
            app._commit_input("duplicate yourself")
            self.assertEqual(calls, ["dup"])
            self.assertIn("another bot", app.caption.lower())
            # Restart launches the replacement first, then shuts this bot down fast.
            app._commit_input("restart")
            self.assertEqual(calls, ["dup", "restart", ("quit", True)])
        finally:
            try:
                root.destroy()
            except Exception:
                pass

        root = tk.Tk()
        calls = []
        try:
            root.withdraw()
            app = mascot.Mascot(
                root, use_voice=False, capture_enabled=False,
                on_duplicate=lambda: False,
                on_quit=lambda fast=False: calls.append(("quit", fast)),
            )
            # Failed duplicate keeps this bot alive and reports the failure.
            app._commit_input("open another bot")
            self.assertIn("Could not", app.caption)
            self.assertEqual(calls, [])
            # Close shuts down immediately, even with a failed/busy assistant.
            app._commit_input("shut down")
            self.assertEqual(calls, [("quit", True)])
            self.assertTrue(app.closed)
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_model_and_thinking_right_click_menu(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        chosen_models = []
        chosen_thinking = []
        try:
            root.withdraw()
            app = mascot.Mascot(
                root, use_voice=False, capture_enabled=False,
                on_set_model=lambda p, m: chosen_models.append((p, m)),
                on_set_thinking=lambda lv: chosen_thinking.append(lv),
            )
            app.inbox.put({
                "type": "settings",
                "model": {"provider": "deepseek", "id": "deepseek-flash", "name": "DeepSeek Flash"},
                "models": [
                    {"provider": "deepseek", "id": "deepseek-flash", "name": "DeepSeek Flash"},
                    {"provider": "deepseek", "id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
                ],
                "thinking": "low",
                "levels": ["off", "low", "high", "max"],
            })
            app._drain()
            menu = app._build_menu()
            labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) != "separator"]
            self.assertIn("Model", labels)
            self.assertIn("Thinking", labels)
            model_labels = [app.model_menu.entrycget(i, "label") for i in range(app.model_menu.index("end") + 1)]
            self.assertTrue(model_labels[0].startswith("✓ DeepSeek Flash"))
            self.assertFalse(model_labels[1].startswith("✓"))
            think_labels = [app.thinking_menu.entrycget(i, "label") for i in range(app.thinking_menu.index("end") + 1)]
            self.assertTrue(think_labels[1].startswith("✓ low"))
            app.model_menu.invoke(1)
            app.thinking_menu.invoke(2)
            self.assertEqual(chosen_models, [("deepseek", "deepseek-v4-pro")])
            self.assertEqual(chosen_thinking, ["high"])
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_tool_typing_station_animation(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=False)
            app.inbox.put({"type": "activity", "kind": "tool", "name": "bash",
                           "label": "Running command", "detail": "ls -la"})
            app.inbox.put({"type": "state", "state": "thinking"})
            app._drain()
            app._render()
            self.assertTrue(app.canvas.find_withtag("sprite"))
            texts = [app.canvas.itemcget(i, "text") for i in app.canvas.find_withtag("sprite")
                     if app.canvas.type(i) == "text"]
            self.assertIn(">", texts)  # command monitor prompt
            hands = app.canvas.find_withtag("hand")
            self.assertGreater(len(hands), 2)  # palm + two prongs per claw
            # Pixel-art scene: crisp rectangles only (plus the shell prompt text),
            # no smooth ovals/polygons/lines in the typing station.
            self.assertTrue(all(app.canvas.type(i) == "rectangle" for i in hands))
            typing_types = {app.canvas.type(i) for i in app.canvas.find_withtag("typing")}
            self.assertFalse(typing_types - {"rectangle", "text"})
            self.assertTrue(any("sprite" in app.canvas.gettags(i) for i in app.canvas.find_all()))

            # Non-command tools keep the station but without the shell prompt.
            app.inbox.put({"type": "activity", "kind": "tool", "name": "grep",
                           "label": "Grepping", "detail": "TODO"})
            app._drain()
            app._render()
            texts = [app.canvas.itemcget(i, "text") for i in app.canvas.find_withtag("sprite")
                     if app.canvas.type(i) == "text"]
            self.assertNotIn(">", texts)

            # Idle clears the tool state and station.
            app.inbox.put({"type": "state", "state": "idle"})
            app._drain()
            self.assertIsNone(app.activity_kind)
            self.assertEqual(app.tool_name, "")
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_auto_listen_after_reply_default_and_toggle(self):
        import tempfile
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        old_env = {k: os.environ.get(k) for k in ("PI_DESKTOP_AUTO_LISTEN", "PI_DESKTOP_AUTO_LISTEN_STATE")}
        for key in old_env:
            os.environ.pop(key, None)
        FakeVoiceSession.instances = []
        from pi_desktop.features.chat import mascot
        original = mascot.VoiceSession
        mascot.VoiceSession = FakeVoiceSession
        self.addCleanup(setattr, mascot, "VoiceSession", original)
        with tempfile.TemporaryDirectory() as td:
            os.environ["PI_DESKTOP_AUTO_LISTEN_STATE"] = os.path.join(td, "auto_listen.txt")
            root = tk.Tk()
            sends, stops = [], []
            try:
                root.withdraw()
                app = mascot.Mascot(
                    root, use_voice=False, capture_enabled=True,
                    winh_send=lambda: (sends.append(True) or True),
                    winh_stop=lambda: (stops.append(True) or True),
                )
                app.listener.keys = FakeKeys([(False, False, 1)] * 20)
                self.assertTrue(app.auto_listen_after_reply)

                # Reply with no active session: Win+H opens, reply stays visible.
                app.inbox.put({"type": "reply", "text": "Auto listen reply."})
                app._drain()
                self.assertTrue(app.winh_active)
                self.assertEqual(app.caption, "Auto listen reply.")
                self.assertIn("Auto-listen: on", app._config_status_text())
                app._stt_on()
                self.assertEqual(len(FakeVoiceSession.instances), 1)
                self.assertTrue(FakeVoiceSession.instances[0].started)
                self.assertEqual(sends, [])
                self.assertEqual(stops, [])

                # Reply while already listening reuses the active microphone session.
                app.inbox.put({"type": "reply", "text": "Second reply."})
                app._drain()
                self.assertTrue(app.winh_active)
                self.assertEqual(app.caption, "Second reply.")
                app._stt_on()
                self.assertEqual(len(FakeVoiceSession.instances), 1)
                self.assertEqual(FakeVoiceSession.instances[0].stop_calls, 0)

                # Voice command turns it off and persists the preference.
                self.assertTrue(app._handle_config_command("turn off auto listen after reply"))
                self.assertFalse(app.auto_listen_after_reply)
                with open(os.environ["PI_DESKTOP_AUTO_LISTEN_STATE"], encoding="utf-8") as fh:
                    self.assertEqual(fh.read().strip(), "0")
                app._cancel_from_escape()
                self.assertFalse(app.winh_active)
                app.inbox.put({"type": "reply", "text": "No auto listen."})
                app._drain()
                self.assertFalse(app.winh_active)
                self.assertEqual(app.caption, "No auto listen.")
                self.assertTrue(app._handle_config_command("auto listen on"))
                self.assertTrue(app.auto_listen_after_reply)
                app.closed = True
                app.shutdown()
            finally:
                try:
                    root.destroy()
                except Exception:
                    pass
            for key, value in old_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_escape_keeps_previous_output_instead_of_cancelled(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=True,
                                winh_send=lambda: True, winh_stop=lambda: None)
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)
            app.inbox.put({"type": "reply", "text": "The previous answer stays here."})
            app._drain()
            app._render()
            self.assertEqual(app.caption, "The previous answer stays here.")
            # Auto-listen default: the reply keeps Win+H listening open.
            self.assertTrue(app.winh_active)

            app.inbox.put({"type": "summon"})
            app._drain()
            self.assertTrue(app.winh_active)
            if app.input_window is not None:
                app.input_window.withdraw()
            app._cancel_from_escape()
            self.assertFalse(app.winh_active)
            self.assertEqual(app.caption, "The previous answer stays here.")
            self.assertNotEqual(app.caption, "Cancelled")

            # Cancelling with a voice phrase also restores the old output.
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            self.assertTrue(app.caption.startswith("Listening"))
            app._commit_input("cancel")
            self.assertEqual(app.caption, "The previous answer stays here.")
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

    def test_dynamic_output_and_input(self):
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        root = tk.Tk()
        commands = []
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=True, on_command=commands.append,
                                winh_send=lambda: True)
            app.listener.keys = FakeKeys([(False, False, 1)] * 20)

            # Long output: full text is retained and the window grows upward.
            long_text = " ".join(f"word{i}" for i in range(120))
            app.set_caption(long_text, 60)
            app._resize_window_to_content()
            self.assertGreater(app.window_h, mascot.CANVAS_H)
            self.assertEqual(app.caption, long_text)
            self.assertIn("word119", " ".join(app._bubble_lines()))
            app._render()
            self.assertGreater(len(app.canvas.find_all()), 0)

            # Very long output: scrolling keeps window height and box width
            # stable, and only marks the bubble layer dirty (no flicker loop).
            huge = " ".join(f"tok{i}" for i in range(1200))
            app.set_caption(huge, 60)
            app._resize_window_to_content()
            h_before = app.window_h
            _, _, _, _, bw_before = app._bubble_metrics()
            app.caption_scroll = 10
            app._resize_window_to_content()
            _, _, above, _, bw_after = app._bubble_metrics()
            self.assertEqual(app.window_h, h_before)
            self.assertEqual(bw_after, bw_before)
            self.assertTrue(above)
            app._render()

            # Long multiline dictation grows the floating input box.
            app.inbox.put({"type": "summon"})
            app._drain()
            if app.input_window is not None:
                app.input_window.withdraw()
            app._winh_on()
            app.input_entry.insert("1.0", "\n".join(f"line {i}" for i in range(6)))
            app._check_winh()
            self.assertGreaterEqual(app.input_lines, 2)

            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass

class EscapeAbortTests(unittest.TestCase):
    def test_escape_aborts_task_when_own_window_focused(self):
        if os.environ.get("CI") == "1":
            self.skipTest("Tk display not guaranteed on CI")
        import tkinter as tk
        from pi_desktop.features.chat import mascot

        aborts = []

        class EscKeys:
            def __init__(self):
                self.pid = os.getpid()

            def escape_down(self):
                return True

            def foreground_pid(self):
                return self.pid

        root = tk.Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False, capture_enabled=True,
                                on_abort=lambda: aborts.append(True))
            app.listener.keys = EscKeys()
            app.assistant_busy = True
            app._escape_edge()
            self.assertEqual(aborts, [True])
            # Already aborting: a second Esc does not re-send abort.
            app._escape_edge()
            self.assertEqual(aborts, [True])
            # Idle resets the latch so the next task can be aborted too.
            app.inbox.put({"type": "state", "state": "idle"})
            app._drain()
            app._aborting = False
            app.assistant_busy = True
            app.listener.keys.pid = os.getpid() + 1  # another app has focus
            app._escape_edge()
            self.assertEqual(aborts, [True])
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass


class MultiBotTests(unittest.TestCase):
    def test_slot_positions_march_left_then_up(self):
        from pi_desktop.instances import slot_position

        home = slot_position(0, 1440, 960)
        second = slot_position(1, 1440, 960)
        self.assertEqual(home, (1440 - 360 - 24, 960 - 214 - 72))
        self.assertLess(second[0], home[0])
        self.assertEqual(second[1], home[1])
        # all positions stay on screen and distinct across the grid
        seen = set()
        for slot in range(18):
            pos = slot_position(slot, 1440, 960)
            self.assertGreaterEqual(pos[0], 8)
            self.assertGreaterEqual(pos[1], 8)
            self.assertNotIn(pos, seen)
            seen.add(pos)

    def test_registry_slots_unique_and_pruned(self):
        import tempfile
        from pi_desktop.instances import Coordinator

        with tempfile.TemporaryDirectory() as td:
            a = Coordinator(pid=os.getpid(), directory=td, session_id="s1")
            b = Coordinator(pid=os.getpid() + 100000, directory=td, session_id="s2")
            self.assertEqual(a.slot, 0)
            self.assertEqual(b.slot, 1)
            # b is not a real running process -> pruned on next register
            c = Coordinator(pid=os.getpid() + 200000, directory=td, session_id="s3")
            self.assertEqual(c.slot, 1)
            a.unregister()
            d = Coordinator(pid=os.getpid() + 300000, directory=td, session_id="s4")
            self.assertEqual(d.slot, 0)
            b.unregister()
            c.unregister()
            d.unregister()

    def test_restart_preferred_slot_reused(self):
        import tempfile
        from pi_desktop.instances import Coordinator

        with tempfile.TemporaryDirectory() as td:
            a = Coordinator(pid=os.getpid(), directory=td, session_id="s1")
            self.assertEqual(a.slot, 0)
            old_env = os.environ.get("PI_DESKTOP_SLOT")
            os.environ["PI_DESKTOP_SLOT"] = "0"
            try:
                # While old bot is still alive, the preferred slot is taken -> next free.
                b = Coordinator(pid=os.getpid() + 100000, directory=td, session_id="s2")
                self.assertEqual(b.slot, 1)
                b.unregister()
                # Old bot unregisters, replacement reuses slot 0.
                a.unregister()
                c = Coordinator(pid=os.getpid() + 200000, directory=td, session_id="s3")
                self.assertEqual(c.slot, 0)
                c.unregister()
            finally:
                if old_env is None:
                    os.environ.pop("PI_DESKTOP_SLOT", None)
                else:
                    os.environ["PI_DESKTOP_SLOT"] = old_env
            a.unregister()

    def test_active_bot_election_and_takeover(self):
        import tempfile
        from pi_desktop.instances import Coordinator

        with tempfile.TemporaryDirectory() as td:
            a = Coordinator(pid=os.getpid(), directory=td, session_id="s1")
            a.claim_active()
            self.assertTrue(a.check_active())
            # use another genuinely running process so b's claim is not treated as stale
            other_pid = os.getppid()
            if other_pid == os.getpid() or other_pid <= 0:
                self.skipTest("no distinct parent pid available")
            b = Coordinator(pid=other_pid, directory=td, session_id="s2")
            b.claim_active()
            self.assertFalse(a.check_active())
            self.assertTrue(b.check_active())
            # dead active bot -> survivor takes over
            b.unregister()
            self.assertTrue(a.check_active())
            a.unregister()
            self.assertFalse(a.active)

    def test_standalone_mascot_stays_active_and_ignores_coordinator_api(self):
        # Mascots created without a coordinator (tests/standalone) must not touch
        # shared active-bot state and always keep local // handling.
        from pi_desktop.features.chat import mascot

        root = __import__("tkinter").Tk()
        try:
            root.withdraw()
            app = mascot.Mascot(root, use_voice=False)
            app.listener.keys = FakeKeys([(False, False, 1)] * 10)
            self.assertIsNone(app.coordinator)
            self.assertTrue(app.is_active)
            app._refresh_active()
            app._claim_active()
            self.assertTrue(app.is_active)
            app.closed = True
            app.shutdown()
        finally:
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
