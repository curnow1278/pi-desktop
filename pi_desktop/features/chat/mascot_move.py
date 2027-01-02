"""Position commands and a per-instance bridge from the Pi RPC child to its mascot."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

POSITIONS = (
    "top-left", "top-center", "top-right", "center-left", "center", "center-right",
    "bottom-left", "bottom-center", "bottom-right", "home",
)
CONTROL_ENV = "PI_DESKTOP_MOVE_DIR"
REQUEST_TTL = 5.0


def parse_move(text):
    match = re.fullmatch(
        r"(?:please\s+)?move\s+(?:(?:yourself|(?:the\s+)?mascot)\s+)?(?:to\s+)?(?:the\s+)?(.+?)\s*[.?!]*",
        text.strip().lower(),
    )
    if not match:
        return None
    target = match[1].strip()
    point = re.fullmatch(r"\(?\s*(-?\d{1,6})(?:\s*,\s*|\s+)(-?\d{1,6})\s*\)?", target)
    if point:
        return int(point[1]), int(point[2])
    name = "-".join(target.removesuffix(" corner").split())
    name = {"left": "center-left", "right": "center-right", "top": "top-center",
            "bottom": "bottom-center", "middle": "center", "centre": "center"}.get(name, name)
    return name if name in POSITIONS else None


def clamp_origin(area, x, y, width, height):
    left, top, right, bottom = area
    return max(left, min(x, right - width)), max(top, min(y, bottom - height))


def snap_origin(area, position, width, height):
    left, top, right, bottom = area
    row, _, col = position.partition("-")
    x = left + 8 if col == "left" else right - width - 8 if col == "right" else (left + right - width) // 2
    y = top + 8 if row == "top" else bottom - height - 8 if row == "bottom" else (top + bottom - height) // 2
    return clamp_origin(area, x, y, width, height)


def to_position(value):
    if isinstance(value, str) and value in POSITIONS:
        return value
    if (isinstance(value, list) and len(value) == 2
            and all(type(n) is int and abs(n) <= 999_999 for n in value)):
        return tuple(value)
    raise ValueError("Use a named position or two integer screen coordinates.")


def _write_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class MoveControl:
    """Only the paired desktop process handles requests in this private directory."""

    def __init__(self):
        self._temp = tempfile.TemporaryDirectory(prefix="pi-mascot-move-")
        self.path = Path(self._temp.name)

    def close(self):
        self._temp.cleanup()

    def poll(self, move):
        for path in self.path.glob("*.request"):
            if not re.fullmatch(r"[0-9a-f]{32}", path.stem):
                continue
            try:
                # Claim before moving so an acknowledgment failure can't repeat the move.
                with path.open("rb") as file:
                    raw = file.read(1025)
                path.unlink()
            except OSError:
                continue
            try:
                if len(raw) > 1024:
                    raise ValueError("Move request is too large.")
                request = json.loads(raw)
                if not isinstance(request, dict):
                    raise ValueError("Invalid move request.")
                deadline = request.get("deadline")
                now = time.time()
                if type(deadline) not in (int, float) or not now <= deadline <= now + REQUEST_TTL:
                    raise ValueError("Move request expired.")
                x, y = move(to_position(request.get("position")))
                result = {"ok": True, "x": x, "y": y}
            except ValueError as exc:
                result = {"ok": False, "error": str(exc)}
            except Exception:
                result = {"ok": False, "error": "Could not move the mascot window."}
            try:
                _write_json(path.with_suffix(".result"), result)
            except OSError:
                pass  # The requester might have already exited or the app is closing.


def request_move(directory, position):
    root = Path(directory)
    request = root / f"{uuid.uuid4().hex}.request"
    result = request.with_suffix(".result")
    deadline = time.time() + REQUEST_TTL
    try:
        _write_json(request, {"position": position, "deadline": deadline})
        while True:
            try:
                return json.loads(result.read_text(encoding="utf-8"))
            except FileNotFoundError:
                if time.time() >= deadline:
                    raise TimeoutError("The mascot did not confirm its new position.")
                time.sleep(0.05)
    finally:
        request.unlink(missing_ok=True)
        result.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Move this Pi Desktop mascot without moving the cursor.")
    parser.add_argument("target", nargs="+", help="Named position (e.g. top-left or home), or X Y")
    args = parser.parse_args()
    position = parse_move("move to " + " ".join(args.target))
    if position is None:
        parser.error("use a named position or two integer screen coordinates")
    directory = os.environ.get(CONTROL_ENV)
    if not directory:
        parser.error("this command must run inside the mascot's Pi session")
    try:
        result = request_move(directory, position)
    except (OSError, TimeoutError):
        result = {"ok": False, "error": "The mascot did not confirm its new position."}
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
