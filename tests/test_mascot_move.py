import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pi_desktop.features.chat.mascot_move import MoveControl, clamp_origin, parse_move, request_move, snap_origin


class MoveCommandTests(unittest.TestCase):
    def test_parse_specific_commands(self):
        for command, expected in (
            ("Move yourself to the top left corner.", "top-left"),
            ("please move the mascot to center", "center"),
            ("move to bottom right", "bottom-right"),
            ("move home", "home"),
            ("move yourself to (-800, 300)", (-800, 300)),
            ("move to 100 -200", (100, -200)),
            ("explain how to move to 100, 200", None),
            ("move the spreadsheet to the left", None),
        ):
            with self.subTest(command=command):
                self.assertEqual(parse_move(command), expected)

    def test_exact_move_command_is_local_even_while_assistant_is_busy(self):
        from pi_desktop.features.chat.mascot import Mascot

        app = SimpleNamespace(input_entry=None, last_input_change=0, last_input_activity=0,
                              _handle_config_command=Mock(return_value=False),
                              _handle_bot_command=Mock(return_value=False),
                              move_self=Mock(), set_caption=Mock(), on_command=Mock(),
                              assistant_busy=True, state="thinking")
        Mascot._commit_input(app, "move yourself to top left")
        app.move_self.assert_called_once_with("top-left")
        app.on_command.assert_not_called()
        app.set_caption.assert_not_called()
        self.assertTrue(app.assistant_busy)
        self.assertEqual(app.state, "thinking")

    def test_placement_on_left_display_and_taskbar_avoidance(self):
        area = (-1280, 30, 0, 990)
        self.assertEqual(snap_origin(area, "top-left", 360, 214), (-1272, 38))
        self.assertEqual(snap_origin(area, "bottom-right", 360, 214), (-368, 768))
        self.assertEqual(clamp_origin(area, -20, 1000, 360, 214), (-360, 776))
        self.assertEqual(clamp_origin(area, -900, 100, 360, 214), (-900, 100))

    def test_move_updates_only_this_window_and_repositions_input(self):
        from pi_desktop.features.chat.mascot import Mascot

        root = Mock()
        root.winfo_x.return_value = -700
        root.winfo_y.return_value = 150
        app = SimpleNamespace(root=root, hidden=False, closed=False, _move_origin=None,
                              _work_area=Mock(return_value=(-1280, 30, 0, 990)),
                              window_w=360, window_h=214,
                              _position_input_window=Mock())
        app._moved_window_origin = Mascot._moved_window_origin.__get__(app)
        self.assertEqual(Mascot.move_self(app, (-700, 150)), (-700, 150))
        root.geometry.assert_called_once_with('+-700+150')
        root.focus_force.assert_not_called()
        app._position_input_window.assert_called_once_with()
        self.assertEqual(app._moved_window_origin(720, 400), (-1060, 30))
        self.assertEqual(app._moved_window_origin(360, 214), (-700, 150))
        root.winfo_x.return_value = -701
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            Mascot.move_self(app, (-850, 150))
        self.assertEqual(app._move_origin, (-700, 150))


class MoveBridgeTests(unittest.TestCase):
    def setUp(self):
        self.control = MoveControl()
        self.addCleanup(self.control.close)

    def test_request_targets_only_its_paired_mascot_and_returns_observed_position(self):
        other = MoveControl()
        self.addCleanup(other.close)
        move = Mock(return_value=(-900, 75))
        unrelated = Mock()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(request_move, self.control.path, (-950, 50))
            deadline = time.monotonic() + 2
            while not future.done() and time.monotonic() < deadline:
                other.poll(unrelated)
                self.control.poll(move)
                time.sleep(0.01)
            self.assertEqual(future.result(timeout=2), {"ok": True, "x": -900, "y": 75})
        unrelated.assert_not_called()
        move.assert_called_once_with((-950, 50))
        self.assertEqual(list(self.control.path.iterdir()), [])

    def test_rejects_expired_and_invalid_requests(self):
        move = Mock()
        for i, payload in enumerate((
            {"deadline": time.time() - 1, "position": "center"},
            {"deadline": time.time() + 2, "position": "not-a-location"},
            {"deadline": time.time() + 2, "position": [True, 50]},
        )):
            path = self.control.path / f"{i:032x}.request"
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.control.poll(move)
            self.assertFalse(path.exists())
            result = json.loads(path.with_suffix(".result").read_text(encoding="utf-8"))
            self.assertFalse(result["ok"])
        move.assert_not_called()
