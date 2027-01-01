from __future__ import annotations

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pi_desktop.features.setup import profile
from pi_desktop.integrations.pi import cli, rpc as assistant
from scripts.package_release import FILES, SOURCE, build


class SetupTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.folder = folder
        self.agent = folder / "agent"
        stack.enter_context(patch.multiple(profile, SETTINGS_PATH=self.agent / "desktop-profile.json", MODELS_PATH=self.agent / "models.json"))
        stack.enter_context(patch.multiple(cli, AGENT_DIR=self.agent, WORKSPACE_DIR=folder / "work"))
        stack.enter_context(patch.multiple(assistant, SESSION_DIR=folder / "sessions", WORKSPACE_DIR=cli.WORKSPACE_DIR))

    def test_blank_profile_cannot_start_a_provider(self):
        self.assertEqual(profile.load_settings()["provider"], "")
        self.assertEqual(profile.load_settings()["model"], "")
        with patch.object(assistant, "pi_command") as cli:
            with self.assertRaises(ValueError):
                assistant.rpc_command("setup-test")
            cli.assert_not_called()

    def test_save_name_and_selection_without_credentials(self):
        profile.save_profile("  小林  ", "native", "vendor/model:latest")
        assistant.save_settings("native", "other", "high")
        self.assertEqual(profile.load_settings(), {"address_as": "小林", "provider": "native", "model": "other", "thinking": "high"})
        with self.assertRaises(ValueError):
            profile.save_profile("one\ntwo", "native", "other")
        with patch.object(assistant, "pi_command", return_value=["node", "pi.js"]):
            self.assertNotIn("小林", " ".join(assistant.rpc_command("setup-test")))
        self.assertFalse((self.agent / "auth.json").exists())

    def test_child_uses_only_desktop_profile_and_os_paths(self):
        with patch.dict(os.environ, {"PI_CODING_AGENT_DIR": "global-profile", "NODE_OPTIONS": "unsafe",
                                     "OPENAI_API_KEY": "fake-inherited-key", "PI_DIARY_DIR": "global-diary",
                                     "OPENAI_BASE_URL": "https://override.invalid", "PATH": "example-path"}):
            env = cli.desktop_env()
        self.assertEqual(env["PI_CODING_AGENT_DIR"], str(self.agent))
        self.assertEqual(env["PATH"], "example-path")
        for key in ("OPENAI_API_KEY", "NODE_OPTIONS", "PI_DIARY_DIR", "OPENAI_BASE_URL"):
            self.assertNotIn(key, env)

    def test_router_merge_does_not_redirect_a_saved_credential(self):
        profile.write_object(profile.MODELS_PATH, {"providers": {"existing": {"baseUrl": "https://existing.invalid"}}})
        rid = profile.add_router("example", "https://router.invalid/v1/", "openai-completions", "vendor/model")
        profile.add_router("example", "https://router.invalid/v1", "openai-completions", "vendor/other")
        profile.add_router("example", "https://router.invalid/v1", "openai-completions", "vendor/model")
        with self.assertRaises(ValueError):
            profile.add_router("example", "https://different.invalid/v1", "openai-completions", "vendor/model")
        providers = profile.read_object(profile.MODELS_PATH)["providers"]
        self.assertEqual(rid, "desktop-router-example")
        self.assertEqual(providers["existing"]["baseUrl"], "https://existing.invalid")
        self.assertEqual(providers[rid]["models"], [{"id": "vendor/model", "input": ["text"]},
                                                     {"id": "vendor/other", "input": ["text"]}])
        self.assertNotIn("apiKey", providers[rid])
        with patch.object(cli, "pi_command", return_value=["node", "pi.js"]):
            self.assertEqual(cli.auth_command(rid, True), ["node", "pi.js", "auth", "login", rid, "--api-key"])
            with self.assertRaises(ValueError):
                cli.auth_command("--something")

    def test_router_transport_validation(self):
        self.assertEqual(profile.router_url("http://[::1]:8080/v1"), "http://[::1]:8080/v1")
        self.assertEqual(profile.router_url("http://127.0.0.1:8080/v1"), "http://127.0.0.1:8080/v1")
        for url in ("http://router.invalid/v1", "https://user:pass@router.invalid/v1", "https://router.invalid?key=a",
                    "https://router.invalid/#x", "https://router.invalid\\@localhost/v1", "file:///example", "https://host:99999/v1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                profile.router_url(url)

    def test_rpc_rejects_fallback_before_dispatching_queued_text(self):
        events = []
        app = assistant.Assistant(events.append)
        app.expected_model = ("explicit", "model")

        class FakeProcess:
            stdin = io.BytesIO()
            killed = False

            def poll(self):
                return None

            def kill(self):
                self.killed = True

        proc = FakeProcess()
        app.proc = proc
        app.pending = ["not for the fallback"]
        app._handle_response({"command": "get_state", "id": "boot-state", "success": True,
                              "data": {"model": {"provider": "different", "id": "model"}}}, proc)
        self.assertTrue(proc.killed)
        self.assertEqual(proc.stdin.getvalue(), b"")
        self.assertFalse(app.ready)
        self.assertEqual(events[-1], {"type": "restore_input", "text": "not for the fallback"})

    def test_wizard_requires_explicit_selection_and_cancel_preserves_preferences(self):
        import tkinter as tk
        from pi_desktop.features.setup.wizard import SetupWizard

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        pair = ("test-provider", "test-model")
        with patch.object(cli, "available_models", return_value=[pair]):
            wizard = SetupWizard(root)
            root.wait_variable(wizard.selected)
        self.assertEqual(wizard.selected.get(), "")
        self.assertEqual(str(wizard.finish_button["state"]), "disabled")
        wizard.finish()
        self.assertFalse(profile.SETTINGS_PATH.exists())
        wizard.name.set("Test pilot")
        wizard.selected.set(wizard.label(*pair))
        wizard.update_finish()
        wizard.finish_button.invoke()
        self.assertTrue(wizard.completed)
        self.assertEqual(profile.load_settings()["address_as"], "Test pilot")
        with patch.object(cli, "available_models", return_value=[pair]):
            reopened = SetupWizard(root)
            root.wait_variable(reopened.selected)
        self.assertEqual(reopened.selected.get(), reopened.label(*pair))
        reopened.name.set("Do not save")
        reopened.cancel()
        self.assertFalse(reopened.completed)
        self.assertEqual(profile.load_settings()["address_as"], "Test pilot")

    def test_release_ignores_local_artifacts_and_is_reproducible(self):
        source = self.folder / "src"
        for name in FILES:
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((SOURCE / name).read_bytes())
        for name in ("auth.json", "models.json", "desktop-profile.json", "mascot.log", "private.jsonl", ".env",
                     "agent/memory/memories.sqlite", "agent/memory/memories.sqlite-journal", "agent/reminders/bank.md",
                     "agent/diary/2000-01-01.md", "agent/memory/worker.json"):
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("mock private artifact", encoding="utf-8")
        first, second = self.folder / "1.zip", self.folder / "2.zip"
        build(source, first)
        build(source, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with ZipFile(first) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {f"pi-desktop/{name}" for name in FILES})

    def test_bundled_personal_tools_persist_across_real_pi_processes(self):
        try:
            cli.pi_command()
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        requests = []
        action = None

        class Router(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(payload)
                called = any(message["role"] == "tool" for message in payload["messages"])
                if action and not called:
                    name, args = action
                    delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call_fixture",
                              "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
                    reason = "tool_calls"
                else:
                    delta = {"role": "assistant", "content": "fixture complete"}
                    reason = "stop"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for data in ({"delta": delta, "finish_reason": None}, {"delta": {}, "finish_reason": reason}):
                    event = {"id": "fixture", "choices": [{"index": 0, **data}]}
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *_):
                pass

        with ExitStack() as stack:
            server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Router))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join, 5)
            stack.callback(server.shutdown)
            cli.prepare_dirs()
            rid = profile.add_router("personal-tools", f"http://127.0.0.1:{server.server_port}/v1",
                                     "openai-completions", "test-chat")
            profile.write_object(self.agent / "auth.json", {rid: {"type": "api_key", "key": "fixture-only"}})
            profile.save_profile("", rid, "test-chat")
            number = 0

            def call(tool=None, **args):
                nonlocal action, number
                requests.clear()
                action = (tool, args) if tool else None
                number += 1
                command = assistant.tui_command(f"personal-tools-{number}") + ["--print", "Run the requested fixture action."]
                proc = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                      env=cli.desktop_env(), cwd=cli.WORKSPACE_DIR, timeout=20)
                self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr).decode(errors="replace"))
                self.assertIn(b"fixture complete", proc.stdout)
                if not tool:
                    self.assertEqual(len(requests), 1)
                    return json.dumps(requests[0]["messages"], ensure_ascii=False)
                self.assertEqual(len(requests), 2)
                names = {item["function"]["name"] for item in requests[0]["tools"]}
                self.assertTrue({"desktop_memory", "desktop_reminders", "desktop_diary", "desktop_voice_capture"}.issubset(names))
                results = [item["content"] for item in requests[-1]["messages"] if item["role"] == "tool"]
                self.assertEqual(len(results), 1)
                return results[0] if isinstance(results[0], str) else json.dumps(results[0], ensure_ascii=False)

            memory_path = self.agent / "memory" / "memories.sqlite"
            call()
            self.assertFalse(memory_path.exists())
            self.assertIn("Saved memory #1", call("desktop_memory", action="save", text="Prefers jasmine tea"))
            self.assertIn("already saved", call("desktop_memory", action="save", text="PREFERS  JASMINE TEA"))
            self.assertNotIn("jasmine", call())
            self.assertIn("jasmine tea", call("desktop_memory", action="search", query="JASMINE"))
            self.assertIn("Updated memory #1", call("desktop_memory", action="update", id=1, text="Prefers oolong tea"))
            self.assertIn("oolong tea", call("desktop_memory", action="list"))
            self.assertIn("Forgot memory #1", call("desktop_memory", action="forget", id=1))
            self.assertIn("No memories", call("desktop_memory", action="list"))
            self.assertTrue(memory_path.is_file())

            self.assertIn("Added reminder", call("desktop_reminders", action="add", text="Test appointment", date="2090-01-01"))
            self.assertIn("Test appointment", call("desktop_reminders", action="list", view="all"))
            self.assertTrue((self.agent / "reminders" / "bank.md").is_file())
            self.assertIn("Diary entry saved", call("desktop_diary", action="add", text="Synthetic diary entry."))
            self.assertIn("Synthetic diary entry", call("desktop_diary", action="search", query="Synthetic"))
            self.assertEqual(len(list((self.agent / "diary").glob("*.md"))), 1)

    def test_real_pi_lists_only_authenticated_fixture_and_sends_name_to_it(self):
        try:
            cli.pi_command()
        except FileNotFoundError as exc:
            self.skipTest(str(exc))
        requests = []

        class Router(BaseHTTPRequestHandler):
            def do_POST(self):
                requests.append((self.path, self.headers.get("Authorization"),
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                events = [
                    {"id": "test", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "fixture reply"}, "finish_reason": None}]},
                    {"id": "test", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                ]
                for event in events:
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

            def log_message(self, *_):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Router) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                model = "vendor/fixture:latest"
                rid = profile.add_router("fixture", f"http://127.0.0.1:{server.server_port}/v1", "openai-completions", model)
                self.assertEqual(cli.available_models(), [])
                login = subprocess.run(cli.auth_command(rid, True), stdin=subprocess.DEVNULL, capture_output=True,
                                       env=cli.desktop_env(), cwd=cli.WORKSPACE_DIR, timeout=15)
                self.assertIn(b"requires an interactive terminal", login.stderr + login.stdout)
                profile.write_object(self.agent / "auth.json", {rid: {"type": "api_key", "key": "fixture-only"}})
                self.assertEqual(cli.available_models(), [(rid, model)])
                self.assertFalse(requests)
                profile.save_profile("Test pilot", rid, model)
                cmd = assistant.tui_command("setup-test") + ["--print", "Say hello"]
                result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                        env=cli.desktop_env(), cwd=cli.WORKSPACE_DIR, timeout=25)
                self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))
                self.assertIn(b"fixture reply", result.stdout)
                self.assertEqual(len(requests), 1)
                path, authorization, payload = requests[0]
                self.assertEqual(path, "/v1/chat/completions")
                self.assertEqual(authorization, "Bearer fixture-only")
                self.assertEqual(payload["model"], model)
                self.assertIn("Test pilot", json.dumps(payload["messages"]))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
