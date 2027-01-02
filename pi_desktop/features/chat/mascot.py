"""Pi desktop mascot: a tiny animated Clawd-style pixel crab with a local voice loop.

The mascot is the face of the standalone Pi Desktop app. It owns the global
Alt+/ listener, microphone, and bubble UI. Recognised commands go to the callback
supplied by desktop.py; replies and state updates arrive through ``post_event``.
"""

from __future__ import annotations

import argparse
import ctypes as c
from ctypes import wintypes as w
import json
import math
import os
from pathlib import Path
import queue
import random
import re
import textwrap
import threading
import time
import unicodedata
import tkinter as tk
import tkinter.font as tkfont

from pi_desktop.features.chat.mathtext import latex_to_pieces, latex_to_unicode
from pi_desktop.features.chat.mascot_move import clamp_origin, parse_move, snap_origin
from pi_desktop.features.voice.stt import ENGINE_LABELS, VoiceSession, get_engine_preference, set_engine_preference
from pi_desktop.features.voice.tts import Speaker, enabled as tts_enabled
from pi_desktop.features.voice.wake import SILENCE_TIMEOUT, VoiceEngine, is_cancel
from pi_desktop.integrations.windows.hotkey import AltSlashListener
from pi_desktop.integrations.windows.window_focus import focus_window, foreground_window, restore_foreground, top_level

BG = "#010203"  # transparent colour key
ORANGE = "#D97757"
ORANGE_DARK = "#B85C3E"
ORANGE_LIGHT = "#F09A7C"
EYE = "#241713"
BUBBLE_BG = "#1D1917"
BUBBLE_FG = "#FFF6ED"
CANVAS_W, CANVAS_H = 360, 214
CANVAS_W_MAX = 720
TEXT_INPUT_HINT = "Type a message · Enter sends · Shift+Enter adds a line · Esc closes"
INPUT_MAX_LINES = 12
LONG_INPUT_MIN_LINES = 5
LONG_INPUT_MAX_LINES = 24
LONG_INPUT_IDLE_TIMEOUT = 300.0
BUBBLE_LINE_H = 17
BUBBLE_TOP = 6
CODE_BG = "#2B2522"
CODE_FG = "#F7D8B5"
LINK_FG = "#7FBFE8"
MUTED_FG = "#B9B0A8"
CELL = 5
SPRITE_CELL = 4.8  # 0.8x the original 6 px cell
SPRITE_BOTTOM_MARGIN = 11.2  # 0.8x the original 14 px bottom margin
# Desk scene: the mascot is raised onto a chair (5 half-cells) and the monitor
# needs a little extra room above the sprite, so the thought cloud sits higher.
TYPING_SCENE_RAISE = 5 * (SPRITE_CELL / 2.0)
TYPING_SCENE_HEADROOM = 16
# New Year / Christmas festive layer: a blocky Santa hat plus five rotating
# animated effect sets (snow, confetti, fireworks, 2027 marquee, streamers).
FESTIVE_HEADROOM = 34.0          # px kept clear above the sprite for hat + effects
FESTIVE_SETS = 5
FESTIVE_CYCLE = 12.0             # seconds each festive look stays on
FESTIVE_RED = "#D7263D"
FESTIVE_RED_DK = "#A5172B"
FESTIVE_RED_HI = "#F05268"
FESTIVE_FUR = "#FFF6ED"
FESTIVE_FUR_DK = "#DCCFC2"
FESTIVE_GOLD = "#FFD166"
FESTIVE_COLORS = ("#FFD166", "#E63946", "#2A9D8F", "#4EA8DE", "#FFF6ED", "#F72585", "#F4A261")
FESTIVE_SPARKLES = (
    (-2.6, -1.4, 0.0, 0), (18.2, -0.2, 1.5, 4), (-3.2, 4.6, 2.4, 1), (19.3, 5.8, 3.2, 0),
    (1.4, -5.1, 4.1, 0), (14.4, -4.9, 5.4, 4), (-1.8, 9.0, 0.8, 2), (17.7, 9.6, 2.9, 3),
    (6.2, -5.6, 1.9, 4), (11.0, -5.4, 3.9, 0),
)
DIGIT_PX = {
    "2": ("111", "001", "111", "100", "111"),
    "0": ("111", "101", "101", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
}
# Thought cloud: the frame is sized from its content every frame, so it grows
# and shrinks with the text instead of using one fixed box.
CLOUD_MIN_W = 264
CLOUD_MAX_W = 420
CLOUD_WIDTH_STEP = 40   # window width changes only in whole steps, so it cannot shiver
CLOUD_PAD_X = 54          # inner safe margin (left/right)
CLOUD_PAD_TOP = 32
CLOUD_PAD_BOTTOM = 30
CLOUD_HEADER_SIZE = 15
CLOUD_TEXT_SIZE = 13
CLOUD_HEADER_H = 24
CLOUD_GAP = 8
CLOUD_LINE_H = 22
CLOUD_ROWS = 5            # latest wrapped lines kept visible
CLOUD_MIN_ROWS = 2
CLOUD_BAR_H = 16          # extra room for the tool progress bar
CLOUD_EASE = 0.24         # per-frame approach to the target frame size
CLOUD_THOUGHT_H = 24
CLOUD_BG = "#FFF6ED"
CLOUD_INK = "#2B211B"
CLOUD_MUTED = "#6E5E51"
CLOUD_BODY = "#4A3B31"    # newest line
CLOUD_FAINT = "#A89888"   # oldest visible line
CLOUD_SHADE = "#F6E9DB"
CLOUD_SHINE = "#FFFFFF"
CLOUD_TAIL_CHARS = 4000   # only the tail of a long stream is laid out

_CJK_PUNCT = "，。！？、；：）》」』】…—·"


def _is_wide_char(ch):
    """True for CJK/emoji-style glyphs, which may break between any two."""
    return unicodedata.east_asian_width(ch) in ("W", "F") or ch in _CJK_PUNCT


def _cloud_tokens(text):
    """Split text into (token, wide) units: words, single wide glyphs, spaces."""
    tokens = []
    buf = ""
    for ch in text:
        if ch.isspace():
            if buf:
                tokens.append((buf, False))
                buf = ""
            tokens.append((" ", False))
        elif _is_wide_char(ch):
            if buf:
                tokens.append((buf, False))
                buf = ""
            tokens.append((ch, True))
        else:
            buf += ch
    if buf:
        tokens.append((buf, False))
    return tokens


def _mix_hex(c1, c2, f):
    """Blend two #RRGGBB colours."""
    f = max(0.0, min(1.0, f))
    out = []
    for i in (1, 3, 5):
        a = int(c1[i:i + 2], 16)
        b = int(c2[i:i + 2], 16)
        out.append(f"{int(round(a + (b - a) * f)):02X}")
    return "#" + "".join(out)


_INLINE_RE = re.compile(
    r"(\$\$[^$]+\$\$|\$(?!\$)[^$\n]+\$|\\\(.+?\\\)|\\\[.+?\\\]|"
    r"`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|~~[^~]+~~|\[[^\]]+\]\([^)]+\)|\*[^*\n]+\*|_[^_\n]+_)"
)


def _math_spans(expr, base_styles=frozenset()):
    """LaTeX -> spans; script pieces carry ``sup``/``sub`` so they can be laid out."""
    spans = []
    for text, level in latex_to_pieces(expr):
        styles = set(base_styles) | {"math"}
        if level > 0:
            styles.add("sup")
        elif level < 0:
            styles.add("sub")
        spans.append((text, frozenset(styles)))
    return spans


def parse_markdown_inline(text, base_styles=frozenset()):
    """Small Markdown+LaTeX inline parser -> [(text, frozenset(styles))]."""
    styles = set(base_styles)
    out = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > pos:
            out.append((text[pos:match.start()], frozenset(styles)))
        token = match.group(0)
        if token.startswith("$$") and token.endswith("$$"):
            out.extend(_math_spans(token[2:-2], styles))
        elif token.startswith("$") and token.endswith("$"):
            out.extend(_math_spans(token[1:-1], styles))
        elif token.startswith("\\(") and token.endswith("\\)"):
            out.extend(_math_spans(token[2:-2], styles))
        elif token.startswith("\\[") and token.endswith("\\]"):
            out.extend(_math_spans(token[2:-2], styles))
        elif token.startswith("`") and token.endswith("`"):
            out.append((token[1:-1], frozenset(styles | {"code"})))
        elif token.startswith("**") or token.startswith("__"):
            out.append((token[2:-2], frozenset(styles | {"bold"})))
        elif token.startswith("~~"):
            out.append((token[2:-2], frozenset(styles | {"strike"})))
        elif token.startswith("["):
            label = token[1:token.index("]")]
            out.append((label, frozenset(styles | {"link"})))
        elif token.startswith("*") or token.startswith("_"):
            out.append((token[1:-1], frozenset(styles | {"italic"})))
        pos = match.end()
    if pos < len(text):
        out.append((text[pos:], frozenset(styles)))
    return out or [("", frozenset(styles))]


def _capture_state_path():
    override = os.environ.get("PI_DESKTOP_CAPTURE_STATE")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "voice_capture.txt"


def _load_capture_default() -> bool:
    env = os.environ.get("PI_DESKTOP_VOICE_CAPTURE")
    if env is not None:
        return env.strip() == "1"
    try:
        return _capture_state_path().read_text(encoding="utf-8").strip() == "1"
    except Exception:
        return False


def _save_capture_pref(enabled: bool) -> None:
    try:
        path = _capture_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("1" if enabled else "0", encoding="utf-8")
    except Exception:
        pass


def _voice_control_path():
    override = os.environ.get("PI_DESKTOP_VOICE_CONTROL")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "voice_control.json"


def _voice_control_ack_path():
    return _voice_control_path().with_name("voice_control_ack.json")


def _read_voice_control():
    try:
        data = json.loads(_voice_control_path().read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _write_json_atomic(path, data) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _long_input_state_path():
    override = os.environ.get("PI_DESKTOP_LONG_INPUT_STATE")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "long_input.txt"


def _load_long_input_default() -> bool:
    env = os.environ.get("PI_DESKTOP_LONG_INPUT")
    if env is not None:
        return env.strip() == "1"
    try:
        return _long_input_state_path().read_text(encoding="utf-8").strip() == "1"
    except Exception:
        return False


def _save_long_input_pref(enabled: bool) -> None:
    try:
        path = _long_input_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("1" if enabled else "0", encoding="utf-8")
    except Exception:
        pass


def _markdown_state_path():
    override = os.environ.get("PI_DESKTOP_MARKDOWN_STATE")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "markdown_render.txt"


def _load_markdown_default() -> bool:
    env = os.environ.get("PI_DESKTOP_MARKDOWN")
    if env is not None:
        return env.strip() != "0"
    try:
        return _markdown_state_path().read_text(encoding="utf-8").strip() != "0"
    except Exception:
        return True


def _save_markdown_pref(enabled: bool) -> None:
    try:
        path = _markdown_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("1" if enabled else "0", encoding="utf-8")
    except Exception:
        pass


def _auto_listen_state_path():
    override = os.environ.get("PI_DESKTOP_AUTO_LISTEN_STATE")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop" / "auto_listen_after_reply.txt"


def _load_auto_listen_default() -> bool:
    env = os.environ.get("PI_DESKTOP_AUTO_LISTEN")
    if env is not None:
        return env.strip() != "0"
    try:
        return _auto_listen_state_path().read_text(encoding="utf-8").strip() != "0"
    except Exception:
        return True


def _save_auto_listen_pref(enabled: bool) -> None:
    try:
        path = _auto_listen_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("1" if enabled else "0", encoding="utf-8")
    except Exception:
        pass


_END_PROMPT_RE = re.compile(
    r"(?:^|[\s,;:，；：])(?P<phrase>(?:"
    r"send(?:\s+(?:it|now|that|this|prompt|message))?|"
    r"that'?s\s+(?:all|it)|that\s+is\s+(?:all|it)|"
    r"tell\s+me\s+now|go\s+ahead|submit(?:\s+it)?|"
    r"right\s+now|"
    r"end\s+(?:prompt|message)|finish(?:\s+it)?|"
    r"thanks(?:\s+(?:a\s+lot|so\s+much))?|thank\s+you|"
    r"let'?s\s+go|"
    r"continue(?:\s+(?:it|now|please))?|"
    r"let'?s\s+continue|"
    r"(?:that(?:'s|\s+is)\s+)?the\s+end\s+of\s+(?:the\s+)?(?:prompt|message|input|dictation)|"
    r"end\s+of\s+(?:the\s+)?(?:prompt|message|input|dictation)|"
    r"(?:this\s+is\s+)?the\s+end\s+of\s+(?:my\s+)?(?:prompt|message|dictation)|"
    r"finished(?:\s+(?:my\s+)?(?:prompt|message|dictation))?|"
    r"i(?:'m|\s+am)\s+done|"
    r"done\s+(?:talking|dictating|typing)"
    r"))[\s.!?。！？]*$",
    re.IGNORECASE,
)


def strip_end_prompt_command(text: str):
    """Remove a trailing 'send' / 'that's all' / 'tell me now' / 'let's go' / 'continue' /
    'end of prompt' / 'that's the end of the prompt' / 'i'm done' command phrase."""
    raw = (text or "").rstrip()
    match = _END_PROMPT_RE.search(raw)
    if not match:
        return raw, False
    before = raw[:match.start()].rstrip(" \t,;:，；：")
    return before, True


_CMD_PREFIX_RES = (
    re.compile(r"^(?:hey|hi)\s+(?:pi|there)\b\s*"),
    re.compile(r"^pi\b\s*"),
    re.compile(r"^(?:please|kindly)\b\s*"),
    re.compile(r"^(?:can|could|would|will)\s+you\b\s*"),
    re.compile(r"^(?:i\s+(?:want|would\s+like)\s+to|i\s+wanna|lets|let\s+me)\b\s*"),
)
_CMD_OFF_RE = re.compile(r"\b(?:off|disable|disabled|deactivate|stop|exit|end|quit|leave|cancel|no)\b")
_CMD_ON_RE = re.compile(r"\b(?:on|enable|enabled|activate|start)\b")
_CMD_TOGGLE_RE = re.compile(r"\btoggle\b")
_CMD_TARGET_STOPWORDS = {
    "to", "too", "for", "of", "in", "on", "at", "about", "that", "which",
    "how", "as", "like", "from", "with", "by", "into", "over", "under",
}
_THINKING_ALIASES = {
    "off": "off", "none": "off", "no": "off", "disable": "off", "disabled": "off",
    "deactivate": "off", "zero": "off",
    "minimal": "minimal", "min": "minimal", "minimum": "minimal", "lowest": "minimal",
    "low": "low", "light": "low", "little": "low", "small": "low", "fast": "low",
    "faster": "low", "quick": "low", "lo": "low",
    "medium": "medium", "med": "medium", "mid": "medium", "normal": "medium",
    "moderate": "medium", "balanced": "medium", "default": "medium",
    "high": "high", "hard": "high", "harder": "high", "heavy": "high", "deep": "high",
    "deeper": "high", "more": "high", "hi": "high",
    "xhigh": "xhigh", "extrahigh": "xhigh", "extra high": "xhigh",
    "veryhigh": "xhigh", "very high": "xhigh", "xtrahigh": "xhigh",
    "max": "max", "maximum": "max", "maximal": "max", "highest": "max", "most": "max",
    "关": "off", "关闭": "off", "无": "off", "最低": "minimal", "最小": "minimal",
    "低": "low", "中": "medium", "高": "high", "超高": "xhigh", "极高": "xhigh",
    "最高": "max", "最大": "max",
}
_LEVEL_FILLER = {
    "the", "my", "your", "a", "an", "to", "too", "at", "please", "level", "mode",
    "thinking", "reasoning", "for", "me", "now", "current", "set", "setting", "use",
}


def normalize_voice_command(text):
    """Lowercase, strip punctuation/filler and leading polite prefixes."""
    low = (text or "").strip().lower().replace("’", "'").replace("'", "")
    low = re.sub(r"[^\w\s]", " ", low, flags=re.UNICODE)
    low = " ".join(low.split())
    for _ in range(5):
        changed = False
        for pat in _CMD_PREFIX_RES:
            match = pat.match(low)
            if match and match.end() > 0:
                low = low[match.end():].strip()
                changed = True
        if not changed:
            break
    return re.sub(r"\s+(?:please|for me|now|thanks)$", "", low).strip()


def _clean_command_target(target):
    value = " ".join((target or "").strip().split())
    value = re.sub(r"\s+(?:please|for me|now)$", "", value).strip()
    return re.sub(r"^(?:the|a|an)\s+", "", value).strip()


def _command_target(value):
    target = _clean_command_target(value)
    if not target:
        return None
    if target.split()[0].lower() in _CMD_TARGET_STOPWORDS:
        return None
    return target


def _bool_intent(clean, default):
    if _CMD_TOGGLE_RE.search(clean):
        return None
    if _CMD_OFF_RE.search(clean):
        return False
    if _CMD_ON_RE.search(clean):
        return True
    return default


def _is_config_status_query(clean):
    if clean in {"status", "settings", "config", "configuration", "current settings"}:
        return True
    if re.match(
        r"^(?:what|which|whats)\s+(?:is\s+|are\s+|the\s+|my\s+|your\s+|current\s+)*"
        r"(?:model|ai|thinking|reasoning|settings?|config|configuration)\b", clean):
        return True
    if re.match(r"^(?:what|which|whats)\s+(?:the\s+|my\s+|current\s+)?(?:model|thinking|reasoning)\b", clean):
        return True
    if re.match(
        r"^(?:show|list|tell me|give me|display)\b.*\b"
        r"(?:settings?|config|configuration|models?|model list|available models|thinking|reasoning|"
        r"thinking levels?|long input|markdown|voice capture|auto[\s-]?listen(?:ing)?|keep listening)\b", clean):
        return True
    if re.match(r"^(?:is|are|am i)\b.*\b(?:long input|markdown|voice capture|auto[\s-]?listen(?:ing)?|keep listening|thinking|reasoning|model)\b", clean) \
            and re.search(r"\b(?:on|off|enabled|disabled|active|using|set)\b", clean):
        return True
    if any(k in clean for k in ("什么模型", "哪个模型", "当前模型", "模型是什么", "模型有哪些",
                                "什么思考", "思考等级", "思考级别", "当前设置", "查看设置", "显示设置")):
        return True
    if clean in {"状态", "设置", "配置"}:
        return True
    return False


def parse_config_command(text):
    """Recognize spoken/typed config commands locally (never sent to the LLM)."""
    clean = normalize_voice_command(text)
    if not clean:
        return None
    if _is_config_status_query(clean):
        spec = {"setting": "status"}
        if re.search(r"\bmodels?\b|\bmodel\s+list\b", clean) and \
                re.search(r"\b(?:list|available|all|options|what|which|show)\b", clean):
            spec["models"] = True
        if re.search(r"\b(?:thinking|reasoning)\b", clean) and \
                re.search(r"\b(?:levels?|options|available|list)\b", clean):
            spec["levels"] = True
        if "模型" in clean and any(k in clean for k in ("什么", "哪个", "哪些", "查看", "显示", "列出", "当前")):
            spec["models"] = True
        if "思考" in clean and any(k in clean for k in ("什么", "哪些", "等级", "级别", "选项")):
            spec["levels"] = True
        return spec
    if re.match(r"^(?:what|which|is|are|does|do|how)\b", clean) and not \
            re.search(r"\b(?:turn|switch|enable|disable|set|change)\b", clean):
        return None

    # Long input mode.
    if re.search(r"\blong\s+(?:input|dictation)\b", clean):
        command_like = bool(re.search(
            r"\b(?:on|off|toggle|mode|enable|disable|start|stop|exit|enter|switch|change|use|go|"
            r"turn|set|put|activate|deactivate)\b", clean)) or clean in {"long input", "long dictation"}
        if command_like:
            if _CMD_TOGGLE_RE.search(clean):
                return {"setting": "long_input", "value": None}
            if _CMD_OFF_RE.search(clean):
                return {"setting": "long_input", "value": False}
            return {"setting": "long_input", "value": True}
        return None
    short_input = bool(re.search(
        r"\b(?:short|normal|single\s+line|standard|regular)\s+(?:input|dictation)\b", clean))
    if short_input and re.search(r"\b(?:switch|change|go|back|enable|use|turn|set|mode|to)\b", clean):
        return {"setting": "long_input", "value": False}
    if "长输入" in clean or "长文本输入" in clean:
        if any(word in clean for word in ("关闭", "关掉", "退出", "停用", "取消", "禁用")):
            return {"setting": "long_input", "value": False}
        if "切" in clean and not any(word in clean for word in ("切到", "切换到", "切入")):
            return {"setting": "long_input", "value": None}
        return {"setting": "long_input", "value": True}
    if ("普通输入" in clean or "短输入" in clean) and \
            any(word in clean for word in ("切", "换", "用", "回", "模式")):
        return {"setting": "long_input", "value": False}

    # Markdown rendering.
    if re.search(r"\bmark\s*down\b", clean):
        if _CMD_TOGGLE_RE.search(clean) or _CMD_OFF_RE.search(clean) or _CMD_ON_RE.search(clean) \
                or "rendering" in clean or clean in {"markdown", "markdown mode"}:
            return {"setting": "markdown", "value": _bool_intent(clean, True)}
        return None

    # Voice capture / microphone.
    if re.search(r"\b(?:voice\s+(?:capture|input)|microphone|mic)\b", clean):
        if _CMD_TOGGLE_RE.search(clean):
            return {"setting": "capture", "value": None}
        if _CMD_OFF_RE.search(clean):
            return {"setting": "capture", "value": False}
        if _CMD_ON_RE.search(clean) or re.search(r"\b(?:turn|switch|set)\b", clean):
            return {"setting": "capture", "value": True}
        return None
    if any(k in clean for k in ("语音捕获", "语音输入", "麦克风")):
        if any(word in clean for word in ("关闭", "关掉", "停用", "禁用")):
            return {"setting": "capture", "value": False}
        if any(word in clean for word in ("开启", "打开", "启用")):
            return {"setting": "capture", "value": True}
        return None

    # Auto-listen after each reply.
    if re.search(r"\b(?:(?:auto|automatically)\s*listen(?:ing)?|listen\s+after\s+(?:each\s+)?(?:reply|output|response)|keep\s+listening(?:\s+after\s+(?:reply|output))?|always\s+listen)\b", clean):
        if _CMD_TOGGLE_RE.search(clean):
            return {"setting": "auto_listen", "value": None}
        if _CMD_OFF_RE.search(clean):
            return {"setting": "auto_listen", "value": False}
        return {"setting": "auto_listen", "value": _bool_intent(clean, True)}
    if any(k in clean for k in ("自动收听", "自动聆听", "回复后继续听", "回答后继续听")):
        if any(word in clean for word in ("关闭", "关掉", "停用", "禁用")):
            return {"setting": "auto_listen", "value": False}
        if any(word in clean for word in ("开启", "打开", "启用")):
            return {"setting": "auto_listen", "value": True}
        return {"setting": "auto_listen", "value": None}

    # Thinking / reasoning level.
    if "思考" in clean or "推理" in clean:
        if re.search(r"(?:关闭|关掉|停用|禁用|不要)(?:一下)?(?:思考|推理)|(?:思考|推理)(?:关闭|关掉|关)$", clean):
            return {"setting": "thinking", "value": "__off__"}
        if re.search(r"(?:开启|打开|启用)(?:一下)?(?:思考|推理)|(?:思考|推理)(?:开启|打开)$", clean):
            return {"setting": "thinking", "value": "__on__"}
        match = re.match(
            r"^(?:把|将)?(?:调整|更改|修改|切换|设置|改|调)?(?:一下)?(?:思考|推理)"
            r"(?:等级|级别|强度)?(?:切换|设置|改|调|调整)?(?:成|为|到)?(.+)$", clean)
        if match:
            target = _command_target(match.group(1))
            if target:
                return {"setting": "thinking", "value": target}
        return None
    if re.search(r"\b(?:thinking|reasoning)\b", clean):
        if re.match(r"^(?:turn|switch)\s+(?:on|off)\b", clean):
            return {"setting": "thinking", "value": "__off__" if re.search(r"\boff\b", clean) else "__on__"}
        if re.match(r"^(?:enable|disable|activate|deactivate)\b", clean):
            off = bool(re.match(r"^(?:disable|deactivate)\b", clean))
            return {"setting": "thinking", "value": "__off__" if off else "__on__"}
        if re.match(r"^(?:thinking|reasoning)\s+(?:level\s+|mode\s+)?(?:on|off)$", clean):
            return {"setting": "thinking", "value": "__on__" if clean.endswith("on") else "__off__"}
        for pat in (
            r"^(?:set|change|switch|put|adjust|lower|raise|increase|decrease)\s+(?:the\s+|my\s+)?"
            r"(?:thinking|reasoning)(?:\s+level|\s+mode)?\s+(?:to|too|at)?\s*(.+)$",
            r"^(?:thinking|reasoning)(?:\s+level|\s+mode)?\s+(?:to|too|at)?\s*(.+)$",
            r"^(?:switch|change|go|set)\s+(?:to|too)?\s*(.+?)\s+(?:thinking|reasoning)(?:\s+(?:level|mode))?$",
            r"^(?:use|give me|put)\s+(.+?)\s+(?:thinking|reasoning)(?:\s+(?:level|mode))?$",
        ):
            match = re.match(pat, clean)
            if match:
                target = _command_target(match.group(1))
                if target:
                    return {"setting": "thinking", "value": target}
        return None
    if re.match(r"^think\s+(?:harder|more|deeply|deeper)$", clean):
        return {"setting": "thinking", "value": "high"}
    if re.match(r"^think\s+(?:less|faster|lighter|quickly)$", clean):
        return {"setting": "thinking", "value": "low"}

    # Model switching.
    if "模型" in clean:
        if re.search(r"(?:什么|哪个|哪些|查看|显示|列出|当前)", clean) and \
                not re.search(r"(?:换成|改成|换到|切到|切换到|设置为|设为|改用)", clean):
            return {"setting": "status", "models": True}
        for pat in (
            r"^(?:把|将)?模型(?:切换|换|更换|改|设置|设)?(?:成|为|到)?(.+)$",
            r"^(?:切换|换|更换|改|设置|使用)(?:一下)?(?:一个)?模型(?:到|成|为)?(.+)$",
        ):
            match = re.match(pat, clean)
            if match:
                target = _command_target(match.group(1))
                if target:
                    return {"setting": "model", "value": target}
        return None
    if re.search(r"\bmodel\b", clean):
        for pat in (
            r"^(?:switch|change|move|set|update)\s+(?:the\s+|my\s+|your\s+)?(?:ai\s+)?model\s+"
            r"(?:to|too|as|into)\s+(.+)$",
            r"^(?:select|choose|use|pick|set)\s+(?:the\s+|my\s+|your\s+)?(?:ai\s+)?model\s+(.+)$",
            r"^(?:the\s+)?model\s+(?:to|too)?\s*(.+)$",
            r"^(?:switch|change|go)\s+(?:to|too)\s+(?:the\s+)?model\s+(.+)$",
            r"^(?:switch|change|go)\s+(?:to|too)\s+(?:the\s+)?(.+?)\s+(?:ai\s+)?model$",
        ):
            match = re.match(pat, clean)
            if match:
                target = _command_target(match.group(1))
                if target:
                    return {"setting": "model", "value": target}
        return None
    return None


def parse_bot_command(text):
    """Recognize spoken/typed bot lifecycle skills locally."""
    clean = normalize_voice_command(text)
    if not clean:
        return None
    if re.match(r"^(?:重启|重新启动)(?:一下)?(?:你自己|机器人|mascot|bot|pi|π)?$", clean) or \
            re.match(r"^(?:重新开|重开)(?:一个)?(?:机器人|bot)?$", clean):
        return {"action": "restart"}
    if re.match(r"^(?:关闭|关掉|退出)(?:一下)?(?:你自己|自己|机器人|mascot|bot|pi|π|程序)?$", clean) or \
            clean in {"关闭这个", "关掉这个", "退出程序", "关闭程序"}:
        return {"action": "close"}
    if re.match(r"^(?:复制|克隆|多开|新开|再开)(?:一下)?(?:一个)?(?:你自己|机器人|mascot|bot|π|pi)?$", clean):
        return {"action": "duplicate"}
    if re.match(r"^(?:restart|relaunch|reboot)(?:\s+(?:yourself|urself|this|the|my|a|new))?"
                r"(?:\s+(?:bot|mascot|pi|pi\s+desktop|desktop|instance))?$", clean) or \
            re.match(r"^replace\s+yourself(?:\s+with\s+(?:a\s+)?new\s+(?:bot|one))?$", clean) or \
            re.match(r"^(?:close|shut\s*down)\s+(?:yourself\s+)?and\s+"
                    r"(?:reopen|restart|open\s+(?:a\s+)?new)(?:\s+(?:bot|mascot|pi|pi\s+desktop))?$", clean):
        return {"action": "restart"}
    if re.match(r"^(?:duplicate|clone|copy)(?:\s+(?:yourself|urself|this|the|a|an|another|new))?"
                r"(?:\s+(?:bot|mascot|pi|pi\s+desktop|desktop|one|instance|copy))?$", clean) or \
            re.match(r"^(?:(?:open|start|spawn|launch|make|create|add)\s+)?"
                    r"(?:another|new|a\s+new|one\s+more)\s+(?:new\s+)?"
                    r"(?:(?:pi\s+desktop|pi|mascot)(?:\s+bot)?|bot|instance|copy)$", clean) or \
            re.match(r"^(?:open|start|spawn|launch)\s+(?:a\s+)?(?:new\s+)?(?:bot|mascot|pi\s+desktop)$", clean):
        return {"action": "duplicate"}
    if re.match(r"^(?:close|quit|exit|shut\s*down|shutdown|terminate|kill)"
                r"(?:\s+(?:yourself|urself|this|the|my|a|it))?"
                r"(?:\s+(?:bot|mascot|pi\s+desktop|pi|desktop|instance|window))?$", clean) or \
            re.match(r"^shut\s+(?:yourself|this\s+bot)\s+down$", clean) or \
            re.match(r"^(?:turn|switch)\s+(?:yourself|this\s+bot)\s+off$", clean):
        return {"action": "close"}
    return None


def _norm_level_target(target):
    text = (target or "").lower().replace("’", "'").replace("'", "")
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    tokens = [token for token in text.split() if token not in _LEVEL_FILLER]
    return " ".join(tokens)


def log_line(message: str) -> None:
    """Append a tiny diagnostic line; never log speech or screen content."""
    try:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PiDesktop"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "mascot.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except Exception:
        pass


class _MonitorInfo(c.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT), ("dwFlags", w.DWORD)]


class _Win32Window:
    user32 = c.WinDLL("user32", use_last_error=True)
    user32.GetParent.restype = w.HWND
    user32.GetParent.argtypes = [w.HWND]
    user32.ShowWindow.restype = w.BOOL
    user32.ShowWindow.argtypes = [w.HWND, c.c_int]
    user32.SetWindowPos.restype = w.BOOL
    user32.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, c.c_uint]
    user32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
    user32.MonitorFromWindow.restype = w.HMONITOR
    user32.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
    user32.MonitorFromPoint.restype = w.HMONITOR
    user32.GetMonitorInfoW.argtypes = [w.HMONITOR, c.POINTER(_MonitorInfo)]
    user32.GetMonitorInfoW.restype = w.BOOL

    @classmethod
    def work_area(cls, hwnd, point=None):
        # MONITOR_DEFAULTTONEAREST works for negative virtual-screen coordinates.
        monitor = (cls.user32.MonitorFromWindow(hwnd, 2) if point is None
                   else cls.user32.MonitorFromPoint(w.POINT(*point), 2))
        info = _MonitorInfo()
        info.cbSize = c.sizeof(info)
        if cls.user32.GetMonitorInfoW(monitor, c.byref(info)):
            rc = info.rcWork
            return rc.left, rc.top, rc.right, rc.bottom
        return None

    @classmethod
    def top_level(cls, child_id: int) -> int:
        parent = cls.user32.GetParent(child_id)
        return int(parent or child_id)

    @classmethod
    def show_topmost(cls, hwnd: int) -> None:
        # Explicit Win32 show/raise, independent of whatever started pythonw.
        cls.user32.ShowWindow(hwnd, 5)  # SW_SHOW
        cls.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)  # NOSIZE|NOMOVE|SHOWWINDOW|TOPMOST


class Mascot:
    def __init__(self, root: tk.Tk, *, use_voice=True, on_command=None, on_history=None, on_quit=None, on_duplicate=None, on_restart=None, capture_enabled=None, markdown_enabled=None, long_input_enabled=None, auto_listen_after_reply=None, on_set_model=None, on_set_thinking=None, on_abort=None, coordinator=None) -> None:
        self.root = root
        self.on_command = on_command
        self.on_history = on_history
        self.on_quit = on_quit
        self.on_duplicate = on_duplicate
        self.on_restart = on_restart
        self.on_set_model = on_set_model
        self.on_set_thinking = on_set_thinking
        self.on_abort = on_abort
        self._aborting = False
        # Multi-bot coordination (None = standalone/test mascot, always active).
        self.coordinator = coordinator
        self.is_active = True if coordinator is None else bool(getattr(coordinator, "active", True))
        self._last_active_check = 0.0
        # Random salt so each launch shuffles the festive effect picks differently.
        self._festive_salt = random.randrange(1 << 30)
        self.current_model = {}
        self.available_models = []
        self.current_thinking = ""
        self.thinking_levels = []
        self.model_menu = None
        self.thinking_menu = None
        self.stt_menu = None
        self.model_submenus = []
        if capture_enabled is None:
            capture_enabled = _load_capture_default()
        self.voice_hardware_allowed = use_voice and os.environ.get("PI_DESKTOP_NO_VOICE") != "1"
        self.capture_enabled = bool(capture_enabled)
        self.use_voice = self.voice_hardware_allowed and self.capture_enabled
        # Mark any pre-existing control command as seen so a stale "toggle"
        # request from before this launch never replays on startup.
        initial_control = _read_voice_control()
        self._voice_control_seen = str(initial_control.get("id") or "") if initial_control else ""
        if markdown_enabled is None:
            markdown_enabled = _load_markdown_default()
        self.markdown_enabled = bool(markdown_enabled)
        if long_input_enabled is None:
            long_input_enabled = _load_long_input_default()
        self.long_input_enabled = bool(long_input_enabled)
        if auto_listen_after_reply is None:
            auto_listen_after_reply = _load_auto_listen_default()
        self.auto_listen_after_reply = bool(auto_listen_after_reply)
        self.inbox = queue.Queue()
        self._visible_hwnd = None
        self._esc_prev = False
        self.state = "idle"
        self.voice_active = False
        self.winh_active = False
        self.assistant_busy = False
        self.stt = None
        self._stt_starting = None
        self.input_window = None
        self.input_entry = None
        self.input_lines = 1
        self.last_input_text = ""
        self.last_input_change = 0.0
        self.last_input_activity = 0.0
        self.prev_foreground = 0
        self.window_h = CANVAS_H
        self.window_w = CANVAS_W
        self._move_origin = None  # requested origin at the mascot's resting size
        self.caption_scroll = 0
        self.caption = ""
        self._recent_prompts = []
        self._pre_listen_caption = ""
        self._pre_listen_until = 0.0
        self._pre_listen_scroll = 0
        self._md_rows = []
        self._md_max_width = 0
        self._md_layout_dirty = True
        self._md_fonts = {}
        self._bubble_dirty = True
        self.activity_kind = None
        self.activity_text = ""
        self.tool_label = ""
        self.tool_detail = ""
        self.tool_name = ""
        self._cloud_w = None
        self._cloud_h = None
        self._cloud_rect = None
        self._cloud_layout_cache = None
        self._input_font = None
        self.input_frame = None
        self.caption_until = 0.0
        self.phase = 0.0
        self.last_reply = ""
        self.closed = False
        self.hidden = False

        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.report_callback_exception = self._report_tk_error
        try:
            root.wm_attributes("-transparentcolor", BG)
        except tk.TclError:
            root.configure(bg=BG)
        root.configure(bg=BG)
        root.title("π")
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        self.home_x = max(8, sw - CANVAS_W - 24)
        self.home_y = max(8, sh - CANVAS_H - 72)
        if coordinator is not None:
            try:
                self.home_x, self.home_y = coordinator.home_position(sw, sh, CANVAS_W, CANVAS_H)
            except Exception as exc:
                log_line(f"slot-position-error {type(exc).__name__}: {exc}")
        root.geometry(f"{CANVAS_W}x{CANVAS_H}+{self.home_x}+{self.home_y}")
        root.protocol("WM_DELETE_WINDOW", self.shutdown)

        self.canvas = tk.Canvas(root, width=CANVAS_W, height=CANVAS_H, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self.drag_start)
        self.canvas.bind("<B1-Motion>", self.drag_move)
        self.canvas.bind("<Button-3>", self.menu)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.drag = (0, 0)

        self.menu_widget = tk.Menu(root, tearoff=0)

        self.speaker = Speaker()
        self.voice = None
        self._start_wake_listener()

        self.listener = AltSlashListener(self._on_double_slash)
        root.after(120, self._ensure_visible)
        self._tick()
        slot_info = f" slot={getattr(coordinator, 'slot', '-')}" if coordinator is not None else ""
        log_line(f"started geometry={root.geometry()}{slot_info} pid={os.getpid()}")

    def post_event(self, payload):
        """Thread-safe way for the assistant/RPC bridge to update the UI."""
        self.inbox.put(payload)

    def _report_tk_error(self, exc, value, tb):
        log_line(f"tk-error {type(exc).__name__}: {value}")

    def _ensure_visible(self):
        self.show()
        if not self.caption:
            if self.capture_enabled:
                self.set_caption("Hi! Press Alt+/ or say Hey Pi", 8)
            else:
                self.set_caption("Hi! Press Alt+/ to type a message", 8)

    def show(self):
        self.hidden = False
        try:
            self.root.deiconify()
            self.root.update_idletasks()
            self.root.lift()
            self.root.attributes("-topmost", True)
            hwnd = self._visible_hwnd
            if hwnd is None:
                hwnd = _Win32Window.top_level(self.root.winfo_id())
                self._visible_hwnd = hwnd
            _Win32Window.show_topmost(hwnd)
        except Exception as exc:
            log_line(f"show-error {type(exc).__name__}: {exc}")

    def hide(self):
        self.hidden = True
        if self.input_window is not None:
            self.end_winh_session(restore=False)
        self._stop_wake_listener()
        self.root.withdraw()

    def summon(self):
        self.inbox.put({"type": "summon"})

    def _on_double_slash(self):
        # Only the active bot reacts to the global Alt+/ hotkey; click a mascot to
        # make it the active one.
        if self.coordinator is not None and not self.is_active:
            return
        self.summon()

    def _claim_active(self):
        """Make this bot the one that owns Alt+/, wake-word listening and Esc."""
        if self.coordinator is None:
            return
        was_active = self.is_active
        try:
            self.coordinator.claim_active()
        except Exception as exc:
            log_line(f"claim-active-error {type(exc).__name__}: {exc}")
            return
        self.is_active = True
        if not was_active and not self.hidden and not self.winh_active:
            self._start_wake_listener()

    def _refresh_active(self):
        """Poll the shared active-bot file and hand over mic/gesture ownership."""
        if self.coordinator is None:
            return
        now = time.monotonic()
        if now - self._last_active_check < 0.25:
            return
        self._last_active_check = now
        try:
            active = bool(self.coordinator.check_active())
        except Exception as exc:
            log_line(f"active-check-error {type(exc).__name__}: {exc}")
            return
        if active == self.is_active:
            return
        self.is_active = active
        if active:
            if not self.hidden and not self.winh_active:
                self._start_wake_listener()
        else:
            self._stop_wake_listener()
            if self.input_window is not None:
                self.end_winh_session(restore=False)

    def _start_wake_listener(self):
        if not self.use_voice or self.closed or self.hidden or self.input_window is not None:
            return
        if self.coordinator is not None and not self.is_active:
            return
        if self.voice is None:
            self.voice = VoiceEngine(self.inbox.put)
            self.voice.start()
            log_line("wake-listener-start")

    def _stop_wake_listener(self):
        voice, self.voice = self.voice, None
        if voice is not None:
            try:
                voice.stop()
            except Exception:
                pass
            log_line("wake-listener-stop")

    def listen_now(self):
        if not self.capture_enabled:
            self.show()
            self.set_caption("Voice capture is disabled", 4)
            return
        if self.winh_active:
            self.cancel_listening()
        else:
            self.start_winh_session()

    def cancel_listening(self):
        if self.winh_active:
            self.end_winh_session(restore_output=True)
        else:
            self.voice_active = False
            self.set_state("idle")
            self._restore_previous_output()

    def _cancel_from_escape(self):
        if self.input_window is not None:
            self.end_winh_session(restore_output=True)
        # Esc is also the Pi TUI stop control: abort a running desktop task.
        if self.assistant_busy:
            self._abort_task()

    def _own_foreground(self) -> bool:
        """True when one of our windows (mascot or input box) has focus."""
        try:
            return self.listener.keys.foreground_pid() == os.getpid()
        except Exception:
            return False

    def _abort_task(self):
        if not self.assistant_busy or self._aborting:
            return
        self._aborting = True
        if self.on_abort:
            self.on_abort()
        else:
            self._aborting = False

    def _escape_edge(self):
        """Close active input, or abort a task while the mascot has focus."""
        if self.winh_active or (
            (self.input_window is not None or self.assistant_busy) and self._own_foreground()
        ):
            self._cancel_from_escape()

    def open_history(self):
        if self.input_window is not None:
            self.end_winh_session(restore=False)
        if self.on_history:
            self.on_history()
        else:
            self.set_caption("History unavailable", 5)

    def _entry_escape(self, _event=None):
        self._cancel_from_escape()
        return "break"

    def _stt_on(self):
        self._stt_starting = None
        if not self.winh_active or not self.capture_enabled or self.closed or self.hidden:
            return
        if self.stt is not None:
            return
        self.stt = VoiceSession(self._stt_emit)
        self.stt.start()
        log_line("stt-session-start")

    def _stt_emit(self, text):
        self.inbox.put({"type": "stt_text", "text": text})

    def _stop_stt(self):
        pending, self._stt_starting = self._stt_starting, None
        if pending is not None:
            self.root.after_cancel(pending)
        session, self.stt = self.stt, None
        if session is not None:
            try:
                session.stop()
            except Exception:
                pass
            log_line("stt-session-stop")

    def _clear_activity(self):
        if self.activity_kind is not None:
            self._bubble_dirty = True
        self.activity_kind = None
        self.activity_text = ""
        self.tool_label = ""
        self.tool_detail = ""
        self.tool_name = ""

    def _ensure_input_window(self):
        if self.input_window is not None:
            try:
                if self.input_window.winfo_exists():
                    return
            except Exception:
                pass
            self.input_window = None
        self.prev_foreground = foreground_window()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=ORANGE)
        frame = tk.Frame(win, bg=BUBBLE_BG)
        frame.pack(fill="both", expand=True, padx=2, pady=2)
        self.input_frame = frame
        self._input_font = tkfont.Font(root=self.root, family="Segoe UI", size=12)
        text = tk.Text(
            frame, font=self._input_font, bg=BUBBLE_BG, fg=BUBBLE_FG,
            insertbackground=ORANGE, relief="flat", highlightthickness=0, bd=0,
            wrap="word", height=1, width=44, undo=True,
        )
        text.pack(fill="both", expand=True, padx=8, pady=6)
        text.bind("<Escape>", self._entry_escape)
        text.bind("<Return>", lambda _e: (self._commit_input(), "break")[1])
        text.bind("<Shift-Return>", self._entry_newline)
        self.input_window = win
        self.input_entry = text
        self.input_lines = 1
        self.last_input_text = ""

    def _entry_newline(self, event):
        entry = event.widget
        if entry.tag_ranges("sel"):
            entry.delete("sel.first", "sel.last")
        entry.insert("insert", "\n")
        entry.see("insert")
        return "break"

    def _input_desired_width(self):
        """Input window width that fits the longest typed line, within bounds."""
        sw = self.root.winfo_screenwidth()
        max_w = min(520, max(360, sw - 40))
        min_w = min(360, max_w)
        entry = self.input_entry
        font = self._input_font
        if entry is None or font is None:
            return max_w
        try:
            text = entry.get("1.0", "end-1c")
            longest = max((font.measure(line) for line in text.split("\n")), default=0)
        except Exception:
            return max_w
        # Frame/text padding on both sides plus a little slack for the caret.
        return int(max(min_w, min(max_w, longest + 44)))

    def _position_input_window(self):
        if self.input_window is None or self.input_entry is None:
            return
        self.root.update_idletasks()
        self.input_window.update_idletasks()
        area = self._work_area()
        w = min(self._input_desired_width(), area[2] - area[0])
        h = min(max(40, self.input_entry.winfo_reqheight() + 18), area[3] - area[1])
        x = self.root.winfo_x() + self._sprite_center_x() - w // 2
        y = self.root.winfo_y() - h - 8
        if y < area[1] and self.root.winfo_y() + self.window_h + 8 + h <= area[3]:
            y = self.root.winfo_y() + self.window_h + 8
        x, y = clamp_origin(area, x, y, w, h)
        self.input_window.geometry(f"{w}x{h}+{x}+{y}")

    def _resize_input_window(self):
        if self.input_entry is None or self.input_window is None:
            return
        try:
            self.input_entry.update_idletasks()
            info = self.input_entry.count("1.0", "end-1c", "displaylines")
            lines = 1 + (int(info[0]) if info else 0)
        except Exception:
            lines = max(1, self.input_entry.get("1.0", "end-1c").count("\n") + 1)
        if self.long_input_enabled:
            lines = max(LONG_INPUT_MIN_LINES, min(LONG_INPUT_MAX_LINES, lines))
        else:
            lines = max(1, min(INPUT_MAX_LINES, lines))
        if lines != self.input_lines:
            self.input_lines = lines
            try:
                self.input_entry.configure(height=lines)
            except Exception:
                pass
        try:
            self.input_entry.see(tk.END)
        except Exception:
            pass
        self._position_input_window()

    def _input_text(self):
        if self.input_entry is None:
            return ""
        try:
            return self.input_entry.get("1.0", "end-1c")
        except Exception:
            return ""

    def _force_input_focus(self):
        """Bring the mascot's input box to the foreground and focus it."""
        win = self.input_window
        if win is None or self.input_entry is None or self.closed:
            return False
        try:
            win.deiconify()
            win.lift()
            win.attributes("-topmost", True)
            win.update_idletasks()
            self.input_entry.focus_force()
        except Exception:
            pass
        ok = False
        try:
            ok = bool(focus_window(top_level(win.winfo_id())))
        except Exception as exc:
            log_line(f"focus-error {type(exc).__name__}: {exc}")
        if ok:
            try:
                self.input_entry.focus_force()
            except Exception:
                pass
        else:
            log_line(f"focus-failed fg={foreground_window()} hwnd={top_level(win.winfo_id())}")
        return ok

    def _retry_input_focus(self, win):
        if not self.closed and self.input_window is win:
            self._force_input_focus()

    def _force_focus_sequence(self):
        """Immediate forced focus plus a short retry if Windows lags."""
        win = self.input_window
        if win is not None and not self._force_input_focus():
            for delay in (60, 180):
                self.root.after(delay, self._retry_input_focus, win)

    def _open_input_window(self):
        self.last_input_change = self.last_input_activity = time.monotonic()
        self._ensure_input_window()
        self._resize_input_window()
        self._force_focus_sequence()
        if (self.caption and not self.caption.startswith("Listening")
                and self.caption != "Cancelled"):
            self._pre_listen_caption = self.caption
            self._pre_listen_until = self.caption_until
            self._pre_listen_scroll = self.caption_scroll

    def open_text_input(self):
        if self.closed:
            return
        self._claim_active()
        self.show()
        if self.input_window is not None:
            self._force_focus_sequence()
            return
        self._open_input_window()
        if not self.assistant_busy and self.state != "speaking":
            self.set_caption(TEXT_INPUT_HINT, 10)

    def start_winh_session(self, keep_caption=False):
        if not self.capture_enabled or self.input_window is not None or self.closed:
            return
        if self.coordinator is not None:
            self._claim_active()
        self.show()
        self._stop_wake_listener()  # release the microphone before dictation starts
        self.winh_active = True
        self.voice_active = True
        self._open_input_window()
        was_speaking = self.state == "speaking"
        self.set_state("listening")
        if self.long_input_enabled:
            self.set_caption("Listening (long input)… press Enter or say send · Esc stops", 65)
        else:
            self.set_caption("Listening… speak now · 60s silence ends", 65)
        if keep_caption and self._pre_listen_caption:
            # Auto-listen after a reply: keep the reply bubble on screen while
            # the dictation box opens underneath it (and don't cut TTS short).
            self.caption = self._pre_listen_caption
            self.caption_until = self._pre_listen_until
            self.caption_scroll = self._pre_listen_scroll
            self._md_layout_dirty = True
            self._bubble_dirty = True
            if was_speaking:
                self.state = "speaking"
        # Let focus settle, then start the DeepSeek-STT microphone session.
        self._stt_starting = self.root.after(140, self._stt_on)

    def end_winh_session(self, caption=None, restore=True, restore_output=False):
        if not self.winh_active and self.input_window is None:
            return
        win, self.input_window = self.input_window, None
        self._stop_stt()
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass
        self.input_entry = None
        self.input_frame = None
        self.last_input_text = ""
        self.input_lines = 1
        was_listening = self.winh_active
        self.winh_active = False
        self.voice_active = False
        if was_listening:
            self.set_state("idle")
        saved_caption = self._pre_listen_caption
        saved_scroll = self._pre_listen_scroll
        self._pre_listen_caption = ""
        self._pre_listen_until = 0.0
        self._pre_listen_scroll = 0
        if restore_output and (was_listening or self.caption in ("", TEXT_INPUT_HINT)):
            self._restore_previous_output(saved_caption, saved_scroll)
        elif caption:
            self.set_caption(caption, 4)
        prev = self.prev_foreground
        self.prev_foreground = 0
        if restore and prev:
            self.root.after(140, lambda h=prev: restore_foreground(h))
        self._start_wake_listener()

    def _ensure_stt_started(self):
        """Keep the DeepSeek-STT microphone session running while listening."""
        if self.stt is None and self._stt_starting is None:
            self._stt_starting = self.root.after(20, self._stt_on)

    def _ensure_listening_after_output(self):
        """Resume dictation after a reply when voice capture is enabled."""
        if not self.auto_listen_after_reply or self.closed:
            return
        if not self.capture_enabled or self.hidden:
            return
        if self.input_window is not None and not self.winh_active:
            return  # never turn an open keyboard-only draft into dictation
        self.show()
        if self.winh_active and self.input_window is not None and self.input_entry is not None:
            self._ensure_stt_started()
            return
        if self.winh_active:
            # Session marked active but its input window is gone: rebuild it.
            self.winh_active = False
            self.voice_active = False
        self.start_winh_session(keep_caption=True)

    def _commit_input(self, explicit_text=None, *, display_text=None):
        if self.input_entry is None and explicit_text is None:
            return
        text = (explicit_text if explicit_text is not None else self._input_text()).strip()
        if not text:
            return
        if self.input_entry is not None:
            self.input_entry.delete("1.0", "end")
            self.last_input_text = ""
            self._resize_input_window()
            try:
                self.input_entry.focus_set()
            except Exception:
                pass
        now = time.monotonic()
        self.last_input_change = now
        self.last_input_activity = now
        if is_cancel(text):
            self.end_winh_session(restore_output=True)
            return
        if self._handle_config_command(text):
            return
        if self._handle_bot_command(text):
            return
        target = parse_move(text)
        if target is not None:
            try:
                self.move_self(target)
            except (ValueError, RuntimeError, tk.TclError) as exc:
                self.set_caption(str(exc), 5)
            else:
                if not self.assistant_busy and self.state != "speaking":
                    self.set_caption("Mascot moved.", 4)
            return
        command = " ".join(text.lower().split())
        if command in {"open history", "show history", "history", "open tui", "open the history", "open history tui"}:
            self.end_winh_session(restore=False)
            self.open_history()
            return
        # A prompt sent while busy interrupts the running task (like Esc
        # followed by new input in a Pi session); it is never stacked.
        self._aborting = False
        self._recent_prompts = (self._recent_prompts + [display_text or text])[-3:]
        self.caption_scroll = 0
        self._md_layout_dirty = self._bubble_dirty = True
        self.assistant_busy = True
        if not self.activity_kind:
            self._bubble_dirty = True
        self.activity_kind = "thinking"
        self.activity_text = ""
        self.tool_label = ""
        self.tool_detail = ""
        self.set_state("thinking")
        if self.on_command:
            self.on_command(text)

    def _check_winh(self):
        if self.input_entry is None:
            return
        now = time.monotonic()
        text = self._input_text()
        if text != self.last_input_text:
            self.last_input_text = text
            self.last_input_change = now
            self.last_input_activity = now
            self._resize_input_window()
            return
        if not self.winh_active:
            return  # keyboard-only drafts never auto-send or time out
        stripped = text.strip()
        if stripped:
            cleaned, has_command = strip_end_prompt_command(stripped)
            if has_command and cleaned:
                # Explicit end-of-prompt phrase (send / that's all / tell me now).
                self._commit_input(cleaned, display_text=stripped)
                return
            if not self.long_input_enabled and now - self.last_input_change >= 3.0:
                self._commit_input()
                return
        idle_timeout = LONG_INPUT_IDLE_TIMEOUT if self.long_input_enabled else SILENCE_TIMEOUT
        if not self.assistant_busy and now - self.last_input_activity >= idle_timeout:
            self.end_winh_session("Voice session ended — say Hey Pi again")


    def _work_area(self, point=None):
        hwnd = self._visible_hwnd or _Win32Window.top_level(self.root.winfo_id())
        return _Win32Window.work_area(hwnd, point) or (
            0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight(),
        )

    def _moved_window_origin(self, width, height):
        x, y = self._move_origin
        return clamp_origin(self._work_area((x, y)), x + CANVAS_W - width, y + CANVAS_H - height,
                            width, height)

    def move_self(self, target):
        """Move this mascot without focus changes, pointer input, or session changes."""
        if self.hidden or self.closed:
            raise ValueError("Show the mascot before moving it.")
        if target == "home":
            point = self.home_x, self.home_y
        elif isinstance(target, tuple):
            point = target
        else:
            point = snap_origin(self._work_area(), target, CANVAS_W, CANVAS_H)
        previous = self._move_origin
        self._move_origin = clamp_origin(self._work_area(point), *point, CANVAS_W, CANVAS_H)
        x, y = self._moved_window_origin(self.window_w, self.window_h)
        try:
            # '+-N' in Tk geometry is a signed virtual-screen origin, not a right/bottom offset.
            self.root.geometry(f"+{x}+{y}")
            self.root.update_idletasks()
            if (self.root.winfo_x(), self.root.winfo_y()) != (x, y):
                raise RuntimeError("Windows did not confirm the requested mascot position.")
        except (tk.TclError, RuntimeError):
            self._move_origin = previous
            raise
        self._position_input_window()
        return x, y

    def drag_start(self, event):
        self._claim_active()
        self.drag = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())
        if self.input_window is None:
            try:
                self.root.focus_force()
            except Exception:
                pass

    def drag_move(self, event):
        self._move_origin = None
        x = event.x_root - self.drag[0]
        y = event.y_root - self.drag[1]
        self.root.geometry(f"+{x}+{y}")
        if self.input_window is not None:
            self._position_input_window()

    def _build_menu(self):
        menu = self.menu_widget
        menu.delete(0, "end")
        if self.capture_enabled and (self.winh_active or self.input_window is None):
            menu.add_command(
                label="Stop listening" if self.winh_active else "Start listening",
                command=self.listen_now,
            )
        else:
            menu.add_command(label="Type a message", command=self.open_text_input)
        menu.add_command(
            label="Disable voice capture" if self.capture_enabled else "Enable voice capture",
            command=self.toggle_capture,
        )
        menu.add_command(
            label="Disable long input mode" if self.long_input_enabled else "Enable long input mode",
            command=self.toggle_long_input,
        )
        menu.add_command(
            label="Disable Markdown rendering" if self.markdown_enabled else "Enable Markdown rendering",
            command=self.toggle_markdown,
        )
        stt_menu = tk.Menu(menu, tearoff=0)
        self.stt_menu = stt_menu
        current_stt = get_engine_preference()
        for engine, label in ENGINE_LABELS.items():
            stt_menu.add_command(
                label=f"{'✓ ' if current_stt == engine else '   '}{label}",
                command=lambda choice=engine: self.set_stt_engine_choice(choice),
            )
        menu.add_cascade(label="Speech-to-text", menu=stt_menu)
        menu.add_separator()

        model_menu = tk.Menu(menu, tearoff=0)
        self.model_menu = model_menu
        self.model_submenus = []
        if self.available_models:
            current_provider = str(self.current_model.get("provider") or "")
            current_id = str(self.current_model.get("id") or "")
            by_provider = {}
            for item in self.available_models:
                provider = str(item.get("provider") or "")
                by_provider.setdefault(provider, []).append(item)

            def add_model_entry(target, item):
                provider = str(item.get("provider") or "")
                model_id = str(item.get("id") or "")
                name = str(item.get("name") or model_id)
                selected = provider == current_provider and model_id == current_id
                label = f"{'✓ ' if selected else '   '}{name} ({model_id})"
                target.add_command(
                    label=label,
                    command=lambda p=provider, m=model_id: self.set_model_choice(p, m),
                )

            if len(by_provider) <= 1:
                for item in self.available_models:
                    add_model_entry(model_menu, item)
            else:
                ordered = sorted(by_provider.keys(), key=lambda p: (p != current_provider, p.lower()))
                for provider in ordered:
                    sub = tk.Menu(model_menu, tearoff=0)
                    self.model_submenus.append(sub)
                    for item in by_provider[provider]:
                        add_model_entry(sub, item)
                    model_menu.add_cascade(label=f"{provider} ({len(by_provider[provider])})", menu=sub)
        else:
            model_menu.add_command(label="No model list yet", state="disabled")
        menu.add_cascade(label="Model", menu=model_menu)

        think_menu = tk.Menu(menu, tearoff=0)
        self.thinking_menu = think_menu
        if self.thinking_levels:
            for level in self.thinking_levels:
                selected = level == self.current_thinking
                think_menu.add_command(
                    label=f"{'✓ ' if selected else '   '}{level}",
                    command=lambda lv=level: self.set_thinking_choice(lv),
                )
        else:
            think_menu.add_command(label="No thinking levels yet", state="disabled")
        menu.add_cascade(label="Thinking", menu=think_menu)

        menu.add_separator()
        if self.assistant_busy:
            menu.add_command(label="Stop current task (Esc)", command=self._abort_task)
        menu.add_command(label="Open history (Pi TUI)", command=self.open_history)
        menu.add_separator()
        menu.add_command(label="Duplicate mascot", command=self.duplicate_bot)
        menu.add_command(label="Restart mascot", command=self.restart_bot)
        menu.add_separator()
        menu.add_command(label="Hide mascot", command=self.hide)
        menu.add_command(label="Quit mascot", command=self.shutdown)
        return menu

    def menu(self, event):
        self._claim_active()
        menu = self._build_menu()
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def set_model_choice(self, provider: str, model_id: str):
        if self.on_set_model:
            self.on_set_model(provider, model_id)
        else:
            self.set_caption("Model switching unavailable", 4)

    def set_thinking_choice(self, level: str):
        if self.on_set_thinking:
            self.on_set_thinking(level)
        else:
            self.set_caption("Thinking switching unavailable", 4)

    def toggle_capture(self):
        self.set_capture_enabled(not self.capture_enabled)

    def _poll_voice_control(self):
        """Apply on/off/toggle/status requests from the assistant or helper tools.

        A small JSON file (voice_control.json) carries {id, action, pid}. Only
        the mascot whose pid matches handles it and answers with an ack file,
        so the assistant can switch its own bot's microphone without going
        through the voice command parser.
        """
        data = _read_voice_control()
        if not data:
            return
        cmd_id = str(data.get("id") or "")
        if not cmd_id or cmd_id == self._voice_control_seen:
            return
        target = data.get("pid")
        if target not in (None, "", 0, "0") and str(target) != str(os.getpid()):
            return
        self._voice_control_seen = cmd_id
        action = str(data.get("action") or "").strip().lower()
        ok = True
        detail = ""
        if action in ("on", "enable", "true", "1"):
            self.set_capture_enabled(True)
            detail = "voice capture on"
        elif action in ("off", "disable", "false", "0"):
            self.set_capture_enabled(False)
            detail = "voice capture off"
        elif action in ("toggle", "flip"):
            self.set_capture_enabled(not self.capture_enabled)
            detail = "voice capture toggled"
        elif action in ("status", "state", "get"):
            detail = "voice capture status"
        else:
            ok = False
            detail = f"unknown action: {action}"
        log_line(f"voice-control action={action} ok={ok} enabled={self.capture_enabled} busy={self.assistant_busy}")
        _write_json_atomic(_voice_control_ack_path(), {
            "id": cmd_id,
            "pid": os.getpid(),
            "ok": ok,
            "action": action,
            "enabled": bool(self.capture_enabled),
            "detail": detail,
            "at": time.time(),
        })

    def toggle_markdown(self):
        self.set_markdown_enabled(not self.markdown_enabled)

    def toggle_long_input(self):
        self.set_long_input_enabled(not self.long_input_enabled)

    def set_stt_engine_choice(self, engine: str):
        try:
            selected = set_engine_preference(engine)
        except Exception as exc:
            log_line(f"stt-pref-error {type(exc).__name__}: {exc}")
            self.set_caption("Could not switch speech-to-text engine", 4)
            return
        active = get_engine_preference()
        log_line(f"stt-engine saved={selected} active={active}")
        if active != selected:
            self.set_caption(f"Saved {ENGINE_LABELS[selected]}; PI_DESKTOP_STT_ENGINE overrides it", 7)
        else:
            self.set_caption(f"Speech-to-text: {ENGINE_LABELS[active]}", 4)

    def set_auto_listen_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.auto_listen_after_reply:
            return
        self.auto_listen_after_reply = enabled
        _save_auto_listen_pref(enabled)
        self.set_caption(
            "Auto-listen after reply enabled" if enabled else "Auto-listen after reply disabled", 4)

    def set_long_input_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.long_input_enabled:
            return
        self.long_input_enabled = enabled
        _save_long_input_pref(enabled)
        if self.winh_active:
            self.last_input_activity = time.monotonic()
            self._resize_input_window()
            if enabled:
                self.set_caption("Long input mode on — pauses won't send · Enter or say send · Esc stops", 8)
            else:
                self.set_caption("Listening… speak now · 60s silence ends", 8)
        else:
            if self.input_window is not None:
                self._resize_input_window()
            self.set_caption("Long input mode enabled" if enabled else "Long input mode disabled", 4)

    def set_markdown_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.markdown_enabled:
            return
        self.markdown_enabled = enabled
        _save_markdown_pref(enabled)
        self._md_layout_dirty = True
        self._bubble_dirty = True
        self._render()

    def set_capture_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self.capture_enabled:
            return
        self.capture_enabled = enabled
        _save_capture_pref(enabled)
        # Switching the microphone never aborts or interrupts a running task:
        # keep its thinking/speaking state and output bubble intact when busy.
        busy = bool(self.assistant_busy) or self.state in ("thinking", "speaking")
        prev_state = self.state
        if not enabled:
            self.use_voice = False
            if self.winh_active:
                self.end_winh_session(restore=True)
            self._stop_wake_listener()
            if busy:
                self.state = prev_state
            else:
                self.set_state("idle")
                self.set_caption("Voice capture disabled — press Alt+/ to type", 5)
        else:
            self.use_voice = self.voice_hardware_allowed
            if not busy:
                self.show()
            if self.use_voice:
                self._start_wake_listener()
                if not busy:
                    self.set_caption("Voice capture enabled — say Hey Pi, Hey there, or Alt+/", 5)
            elif not busy:
                self.set_caption("Voice capture enabled (microphone unavailable)", 5)

    def _match_model(self, target):
        """Find the model whose id/name/provider best matches a spoken target."""
        raw = str(target or "")
        norm = re.sub(r"[^a-z0-9]", "", raw.lower())
        wanted = [tok for tok in re.split(r"[^a-z0-9]+", raw.lower()) if tok]
        if not norm:
            return None, []
        scored = []
        for model in self.available_models:
            provider = str(model.get("provider") or "")
            model_id = str(model.get("id") or "")
            name = str(model.get("name") or model_id)
            fields = [model_id, name, provider, f"{provider}/{model_id}", f"{provider} {name}"]
            compacts = [re.sub(r"[^a-z0-9]", "", field.lower()) for field in fields if field]
            compacts = [item for item in compacts if item]
            tokens = set()
            for field in fields:
                tokens.update(tok for tok in re.split(r"[^a-z0-9]+", field.lower()) if tok)
            score = 0
            if norm in compacts:
                score = 100
            elif any(item.startswith(norm) for item in compacts):
                score = 80
            elif any(norm in item for item in compacts):
                score = 60
            elif wanted and all(tok in tokens for tok in wanted):
                score = 50
            if score:
                scored.append((score, model))
        if not scored:
            return None, []
        best_score = max(score for score, _ in scored)
        best = []
        seen = set()
        for score, model in scored:
            if score != best_score:
                continue
            key = (model.get("provider"), model.get("id"))
            if key in seen:
                continue
            seen.add(key)
            best.append(model)
        if len(best) == 1:
            return best[0], best
        return None, best

    @staticmethod
    def _model_label(model):
        name = str(model.get("name") or model.get("id") or "")
        model_id = str(model.get("id") or "")
        if not name:
            return model_id
        if model_id and model_id.lower() != name.lower():
            return f"{name} ({model_id})"
        return name

    def _resolve_thinking(self, target):
        raw = _norm_level_target(target)
        if raw in {"__on__", "on", "enable", "enabled", "start"}:
            levels = self.thinking_levels or ["off", "minimal", "low", "medium", "high"]
            for pref in ("medium", "low"):
                if pref in levels:
                    return pref
            for level in levels:
                if level != "off":
                    return level
            return "medium"
        if raw in {"__off__", "off", "disable", "disabled", "none", "no", "stop"}:
            return "off"
        if not raw:
            return None
        compact = raw.replace(" ", "")
        level = _THINKING_ALIASES.get(raw) or _THINKING_ALIASES.get(compact)
        if level:
            return level
        if self.thinking_levels:
            for available in self.thinking_levels:
                if re.sub(r"[^a-z0-9]", "", available.lower()) == compact:
                    return available
        if compact in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
            return compact
        return None

    def _config_status_text(self, include_models=False, include_levels=False):
        current = self.current_model or {}
        if current:
            model_text = self._model_label(current)
            provider = str(current.get("provider") or "")
            model_id = str(current.get("id") or "")
            if provider and model_id:
                model_text += f" [{provider}/{model_id}]"
        else:
            model_text = "(not ready)"
        thinking = self.current_thinking or "(unknown)"
        if include_levels and self.thinking_levels:
            thinking += " — options: " + ", ".join(self.thinking_levels)
        parts = [
            f"Model: {model_text}",
            f"Thinking: {thinking}",
            f"Long input: {'on' if self.long_input_enabled else 'off'}",
            f"Markdown: {'on' if self.markdown_enabled else 'off'}",
            f"Voice capture: {'on' if self.capture_enabled else 'off'}",
            f"Auto-listen: {'on' if self.auto_listen_after_reply else 'off'}",
        ]
        text = " · ".join(parts)
        if include_models and self.available_models:
            names = [self._model_label(model) for model in self.available_models[:8]]
            more = f" (+{len(self.available_models) - 8} more)" if len(self.available_models) > 8 else ""
            text += " · Available models: " + ", ".join(names) + more
        return text

    def _handle_bot_command(self, text):
        """Run a locally recognized bot lifecycle skill (duplicate/restart/close)."""
        spec = parse_bot_command(text)
        if spec is None:
            return False
        action = spec.get("action")
        if action == "duplicate":
            cb = self.on_duplicate
            if cb is None:
                self.set_caption("Duplicate isn't available", 4)
                return True
            try:
                ok = cb()
            except Exception as exc:
                log_line(f"duplicate-error {type(exc).__name__}: {exc}")
                ok = False
            if ok is False:
                self.set_caption("Could not open another bot", 6)
            else:
                self.set_caption("Opening another bot…", 5)
            return True
        if action == "restart":
            cb = self.on_restart
            if cb is None:
                self.set_caption("Restart isn't available", 4)
                return True
            try:
                ok = cb()
            except Exception as exc:
                log_line(f"restart-error {type(exc).__name__}: {exc}")
                ok = False
            if ok is False:
                self.set_caption("Could not restart bot", 6)
                return True
            self.shutdown(fast=True)
            return True
        if action == "close":
            self.shutdown(fast=True)
            return True
        return False

    def duplicate_bot(self):
        return self._handle_bot_command("duplicate")

    def restart_bot(self):
        return self._handle_bot_command("restart")

    def _handle_config_command(self, text):
        """Apply a locally recognized voice/typed configuration command."""
        spec = parse_config_command(text)
        if spec is None:
            # Fallback: “switch to deepseek flash” when that names a real model.
            clean = normalize_voice_command(text)
            match = re.match(r"^(?:switch|change|go)\s+(?:to|too)\s+(.+)$", clean)
            if match and self.available_models:
                target = _command_target(match.group(1))
                if target:
                    choice, _ = self._match_model(target)
                    if choice is not None:
                        spec = {"setting": "model", "value": target}
        if spec is None:
            return False
        setting = spec.get("setting")
        value = spec.get("value")
        if setting == "status":
            self.set_caption(
                self._config_status_text(bool(spec.get("models")), bool(spec.get("levels"))), 12)
            return True
        if setting == "long_input":
            if value is None:
                self.set_long_input_enabled(not self.long_input_enabled)
            elif bool(value) == self.long_input_enabled:
                self.set_caption(f"Long input mode is already {'on' if value else 'off'}", 5)
            else:
                self.set_long_input_enabled(bool(value))
            return True
        if setting == "markdown":
            enabled = (not self.markdown_enabled) if value is None else bool(value)
            changed = enabled != self.markdown_enabled
            self.set_markdown_enabled(enabled)
            state = "enabled" if enabled else "disabled"
            self.set_caption(
                f"Markdown rendering is already {state}" if not changed else f"Markdown rendering {state}", 5)
            return True
        if setting == "capture":
            enabled = (not self.capture_enabled) if value is None else bool(value)
            if enabled == self.capture_enabled:
                self.set_caption(f"Voice capture is already {'enabled' if enabled else 'disabled'}", 5)
            else:
                self.set_capture_enabled(enabled)
            return True
        if setting == "auto_listen":
            enabled = (not self.auto_listen_after_reply) if value is None else bool(value)
            if enabled == self.auto_listen_after_reply:
                self.set_caption(f"Auto-listen after reply is already {'on' if enabled else 'off'}", 5)
            else:
                self.set_auto_listen_enabled(enabled)
            return True
        if setting == "model":
            target = _clean_command_target(value)
            if not self.available_models:
                self.set_caption("Model list isn't ready yet — try again in a moment", 6)
                return True
            choice, matches = self._match_model(target)
            if choice is None:
                if matches:
                    names = ", ".join(self._model_label(model) for model in matches[:5])
                    more = f" (+{len(matches) - 5} more)" if len(matches) > 5 else ""
                    self.set_caption(f"Which model? {names}{more} — say the full name", 10)
                else:
                    names = ", ".join(self._model_label(model) for model in self.available_models[:6])
                    more = f" (+{len(self.available_models) - 6} more)" if len(self.available_models) > 6 else ""
                    self.set_caption(f"No model matches “{target}”. Available: {names}{more}", 10)
                return True
            current = self.current_model or {}
            if choice.get("provider") == current.get("provider") and choice.get("id") == current.get("id"):
                self.set_caption(f"Already using {self._model_label(choice)}", 6)
                return True
            self.set_model_choice(str(choice.get("provider") or ""), str(choice.get("id") or ""))
            return True
        if setting == "thinking":
            target = _clean_command_target(value)
            level = self._resolve_thinking(target)
            if level is None:
                if len(_norm_level_target(target).split()) <= 2:
                    options = ", ".join(self.thinking_levels) or "off, minimal, low, medium, high, xhigh, max"
                    self.set_caption(f"Unknown thinking level “{target}”. Options: {options}", 10)
                    return True
                return False
            if self.thinking_levels and level not in self.thinking_levels:
                options = ", ".join(self.thinking_levels)
                self.set_caption(f"Thinking level “{level}” isn't available for this model. Options: {options}", 10)
                return True
            if level == self.current_thinking:
                self.set_caption(f"Thinking is already {level}", 6)
                return True
            self.set_thinking_choice(level)
            return True
        return False

    def set_state(self, state):
        if state in ("idle", "listening", "thinking", "speaking"):
            self.state = state
            if state == "listening":
                if self.long_input_enabled:
                    self.caption = "Listening (long input)… press Enter or say send · Esc stops"
                else:
                    self.caption = "Listening… say cancel or Esc"
                self.caption_until = time.monotonic() + 30

    def _restore_previous_output(self, caption=None, scroll=None):
        """Put the pre-listening output back instead of showing a cancel notice."""
        if caption is None:
            caption, scroll = self._pre_listen_caption, self._pre_listen_scroll
            self._pre_listen_caption = ""
            self._pre_listen_scroll = 0
        if not caption:
            caption = self.last_reply
        if caption:
            self.set_caption(caption, max(20, min(180, len(caption) // 3)))
            self.caption_scroll = scroll or 0
            self._bubble_dirty = True
        elif self.caption.startswith("Listening") or self.caption in ("Cancelled", TEXT_INPUT_HINT):
            self.set_caption("", 1)

    def set_caption(self, text, ttl=12):
        # Store the complete text; wrapping and any scrolling are visual only.
        new_caption = (text or "").strip()
        if new_caption != self.caption:
            self._md_layout_dirty = True
            self._bubble_dirty = True
        self.caption = new_caption
        self.caption_scroll = 0
        self.caption_until = time.monotonic() + ttl

    def _display_caption(self):
        if self._recent_prompts:
            return "\n\n".join(f"You: {text}" for text in self._recent_prompts)
        return self.caption

    def _clear_recent_prompts(self):
        if self._recent_prompts:
            self._recent_prompts.clear()
            self.caption_scroll = 0
            self._md_layout_dirty = self._bubble_dirty = True

    def _drain(self):
        while True:
            try:
                event = self.inbox.get_nowait()
            except queue.Empty:
                break
            kind = event.get("type")
            if kind == "summon":
                if self.coordinator is not None and not self.is_active:
                    continue
                # Alt+/ opens or refocuses input; it never toggles it off.
                if self.winh_active:
                    self.show()
                    self._force_focus_sequence()
                    self._ensure_stt_started()
                elif self.capture_enabled and self.input_window is None:
                    self.start_winh_session()
                else:
                    self.open_text_input()
            elif kind == "stt_text":
                if not self.winh_active or self.input_entry is None:
                    continue
                text = str(event.get("text") or "").strip()
                if not text:
                    continue
                try:
                    existing = self._input_text()
                    prefix = "" if not existing or existing.endswith((" ", "\n")) else " "
                    self.input_entry.insert("end", prefix + text)
                except Exception:
                    pass
            elif kind == "wake":
                if self.coordinator is not None and not self.is_active:
                    continue
                log_line("wake-detected")
                if self.capture_enabled and not self.winh_active:
                    self.start_winh_session()
            elif kind == "state":
                new_state = str(event.get("state", "idle"))
                # Extension settles right after a reply; let the local speech
                # finish before returning to idle.
                if new_state == "idle" and self.state == "speaking":
                    continue
                if new_state in ("listening", "thinking") and self.state == "speaking":
                    self.speaker.stop()
                if new_state == "thinking":
                    self.assistant_busy = True
                    if not self.activity_kind:
                        self._bubble_dirty = True
                        self.activity_kind = "thinking"
                        self.activity_text = ""
                elif new_state == "idle":
                    self.assistant_busy = False
                    self._aborting = False
                    self._clear_recent_prompts()
                    self._clear_activity()
                    # Start the 60 s silence timer only after the bot finishes
                    # its reply/thinking, never while it is working.
                    self.last_input_activity = time.monotonic()
                if new_state == "idle" and self.voice_active and self.state != "idle":
                    # The assistant finished, but the voice session is still
                    # open for follow-up speech; keep the listening animation.
                    self.state = "listening"
                else:
                    self.set_state(new_state)
            elif kind == "reply":
                text = str(event.get("text", "")).strip()
                if not text:
                    continue
                self.last_reply = text
                self._clear_recent_prompts()
                self._clear_activity()
                self.set_caption(text, max(20, min(180, len(text) // 3)))
                if tts_enabled():
                    self.speaker.stop()
                    self.set_state("speaking")
                    self.speaker.speak(text, done=lambda: self.inbox.put({"type": "state", "state": "idle"}))
                else:
                    self.state = "listening" if self.voice_active else "idle"
                self._ensure_listening_after_output()
            elif kind == "heard":
                # Test/legacy hook: commit a completed utterance directly.
                self._commit_input(str(event.get("text", "")))
            elif kind == "activity":
                akind = str(event.get("kind") or "")
                if akind == "tool":
                    if self.activity_kind is None:
                        self._bubble_dirty = True
                    self.activity_kind = "tool"
                    self.tool_label = str(event.get("label") or "Working")
                    self.tool_detail = str(event.get("detail") or "")
                    self.tool_name = str(event.get("name") or "")
                elif akind == "thinking":
                    if self.activity_kind is None:
                        self._bubble_dirty = True
                    self.activity_kind = "thinking"
                    self.activity_text = str(event.get("text") or "")
                    self.tool_label = ""
                    self.tool_detail = ""
            elif kind == "restore_input":
                text = str(event.get("text") or "").strip()
                if text and self.input_entry is not None:
                    current = self._input_text().strip()
                    merged = text if not current else text + "\n" + current
                    self.input_entry.delete("1.0", "end")
                    self.input_entry.insert("1.0", merged)
                    self.last_input_text = merged
                    self.last_input_change = time.monotonic()
                    self._resize_input_window()
            elif kind == "settings":
                model = event.get("model")
                if isinstance(model, dict) and model:
                    self.current_model = dict(model)
                models = event.get("models")
                if isinstance(models, list):
                    self.available_models = [m for m in models if isinstance(m, dict)]
                if isinstance(event.get("thinking"), str):
                    self.current_thinking = event.get("thinking")
                levels = event.get("levels")
                if isinstance(levels, list):
                    self.thinking_levels = [str(x) for x in levels]
            elif kind == "progress":
                self.set_caption(str(event.get("text", "Working…")), 20)
            elif kind == "notice":
                self.set_caption(str(event.get("message", "")), 8)
            elif kind == "error":
                self.assistant_busy = False
                self._aborting = False
                self._clear_recent_prompts()
                self._clear_activity()
                self.last_input_activity = time.monotonic()
                log_line(f"voice-error {event.get('message', '')}")
                self.set_caption(str(event.get("message", "Voice error")), 8)
                self.set_state("idle")
            elif kind == "wake-debug":
                log_line(f"wake-debug {event.get('text', '')[:80]}")
            elif kind == "wake-info":
                log_line(f"wake-info {event.get('text', '')[:120]}")
            elif kind == "idle":
                if self.winh_active:
                    self.end_winh_session("Voice session ended — say Hey Pi again")
            elif kind == "shutdown":
                self.shutdown()

    def _md_font(self, *, size=12, bold=False, italic=False, code=False, underline=False, overstrike=False, math=False):
        key = (size, bold, italic, code, underline, overstrike, math)
        font = self._md_fonts.get(key)
        if font is None:
            font = tkfont.Font(
                root=self.root,
                family="Consolas" if code else "Segoe UI",
                size=size,
                weight="bold" if bold else "normal",
                slant="italic" if italic else "roman",
                underline=underline,
                overstrike=overstrike,
            )
            self._md_fonts[key] = font
        return font

    def _segment_style(self, styles, heading=0, code_block=False):
        math = "math" in styles
        if math:
            script = "sup" in styles or "sub" in styles
            font = self._md_font(size=9 if script else 12, math=True)
            return font, "#FFE8B8", None
        code = code_block or "code" in styles
        bold = "bold" in styles or heading > 0
        italic = "italic" in styles
        underline = "link" in styles
        overstrike = "strike" in styles
        if heading == 1:
            size = 17
        elif heading == 2:
            size = 15
        elif heading == 3:
            size = 13
        else:
            size = 11 if code else 12
        font = self._md_font(size=size, bold=bold, italic=italic, code=code, underline=underline, overstrike=overstrike)
        if code:
            color = CODE_FG
        elif "link" in styles:
            color = LINK_FG
        elif "strike" in styles:
            color = MUTED_FG
        elif heading:
            color = ORANGE_LIGHT
        elif italic:
            color = MUTED_FG
        else:
            color = BUBBLE_FG
        bg = CODE_BG if "code" in styles else None
        return font, color, bg

    def _wrap_inline_rows(self, spans, *, heading=0, prefix=None, prefix_color=ORANGE_LIGHT, max_width=320, center=False):
        rows = []
        cur_segments = []
        cur_width = 0.0

        def row_height(segments):
            if not segments:
                return 6
            base = max(seg[1].metrics("linespace") for seg in segments) + 4
            if any(seg[4] for seg in segments):
                base += 2
            return base + (4 if heading else 0)

        pending_space = False

        def flush():
            nonlocal cur_segments, cur_width, pending_space
            if cur_segments:
                rows.append({
                    "segments": cur_segments,
                    "height": row_height(cur_segments),
                    "code": False,
                    "rule": False,
                    "center": center,
                })
            cur_segments = []
            cur_width = 0.0
            pending_space = False

        def append_span(text, font, color, bg, dy=0, sticky=False):
            nonlocal cur_width, pending_space
            parts = re.split(r"(\s+)", text)
            for part in parts:
                if not part:
                    continue
                if part.isspace():
                    if not sticky:
                        pending_space = True
                    continue
                if pending_space:
                    if cur_segments and not sticky:
                        space_w = font.measure(" ")
                        if cur_width + space_w <= max_width:
                            cur_segments.append((" ", font, color, None, 0))
                            cur_width += space_w
                    pending_space = False
                word_w = font.measure(part)
                if cur_segments and cur_width + word_w > max_width and not sticky:
                    flush()
                if word_w > max_width and not sticky:
                    for ch in part:
                        cw = font.measure(ch)
                        if cur_segments and cur_width + cw > max_width:
                            flush()
                        cur_segments.append((ch, font, color, bg, dy))
                        cur_width += cw
                else:
                    cur_segments.append((part, font, color, bg, dy))
                    cur_width += word_w

        if prefix:
            pfont = self._md_font(size=12, bold=(heading > 0))
            append_span(prefix, pfont, prefix_color, None)
        spans = list(spans)
        idx = 0
        while idx < len(spans):
            group = [spans[idx]]
            nxt = idx + 1
            while nxt < len(spans) and ("sup" in spans[nxt][1] or "sub" in spans[nxt][1]):
                group.append(spans[nxt])
                nxt += 1
            idx = nxt
            # keep a base and its scripts on one row: break before the group instead
            total = sum(
                self._segment_style(gstyles, heading=heading)[0].measure(gtext)
                for gtext, gstyles in group if gtext
            )
            if cur_segments and cur_width + total > max_width:
                flush()
            for text, styles in group:
                if not text:
                    continue
                font, color, bg = self._segment_style(styles, heading=heading)
                script = "sup" in styles or "sub" in styles
                dy = -3 if "sup" in styles else (4 if "sub" in styles else 0)
                append_span(text, font, color, bg, dy=dy, sticky=script)
        flush()
        return rows

    def _ensure_markdown_layout(self):
        if not self._md_layout_dirty:
            return
        self._md_layout_dirty = False
        rows = []
        caption = self._display_caption()
        if not caption:
            self._md_rows = []
            self._md_max_width = 0
            return
        max_width = self.window_w - 16 - 28
        lines = caption.splitlines()
        if self._recent_prompts or not self.markdown_enabled:
            plain_rows = []
            for raw_line in (lines or [""]):
                if not raw_line.strip():
                    if plain_rows and plain_rows[-1]["height"] > 6:
                        plain_rows.append({"segments": [], "height": 6, "code": False, "rule": False})
                    continue
                plain_rows.extend(self._wrap_inline_rows([(raw_line, frozenset())], max_width=max_width))
            self._md_rows = plain_rows
            self._md_max_width = 0
            for row in plain_rows:
                width = sum(seg[1].measure(seg[0]) for seg in row["segments"])
                self._md_max_width = max(self._md_max_width, width)
            return
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            if stripped.startswith("$$") or stripped.startswith("\\["):
                open_tok = "$$" if stripped.startswith("$$") else "\\["
                close_tok = "$$" if open_tok == "$$" else "\\]"
                first = stripped[len(open_tok):]
                parts = []
                if close_tok in first:
                    parts.append(first.split(close_tok, 1)[0])
                    i += 1
                else:
                    if first.strip():
                        parts.append(first)
                    i += 1
                    while i < len(lines) and close_tok not in lines[i]:
                        parts.append(lines[i])
                        i += 1
                    if i < len(lines):
                        parts.append(lines[i].split(close_tok, 1)[0])
                        i += 1
                expr = " ".join(parts).strip()
                spans = _math_spans(expr)
                if spans:
                    rows.extend(self._wrap_inline_rows(spans, max_width=max_width, center=True))
                continue
            if stripped.startswith("```"):
                i += 1
                code_lines = []
                while i < len(lines) and not lines[i].strip().startswith("```"):
                    code_lines.append(lines[i])
                    i += 1
                if i < len(lines):
                    i += 1
                code_font = self._md_font(size=9, code=True)
                max_chars = max(12, int(max_width / max(1, code_font.measure("M"))))
                for code_line in (code_lines or [""]):
                    wrapped = textwrap.wrap(
                        code_line, width=max_chars, replace_whitespace=False,
                        drop_whitespace=False, break_long_words=True,
                    ) or [""]
                    for wl in wrapped:
                        rows.append({
                            "segments": [(wl or " ", code_font, CODE_FG, CODE_BG, 0)],
                            "height": code_font.metrics("linespace") + 6,
                            "code": True,
                            "rule": False,
                        })
                continue
            if not stripped:
                if rows and not rows[-1].get("rule") and rows[-1]["height"] > 6:
                    rows.append({"segments": [], "height": 6, "code": False, "rule": False})
                i += 1
                continue
            if re.match(r"^(?:---+|\*\*\*+|___+)\s*$", stripped):
                rows.append({"segments": [], "height": 8, "code": False, "rule": True})
                i += 1
                continue
            heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped)
            if heading_match:
                level = min(3, len(heading_match.group(1)))
                spans = parse_markdown_inline(heading_match.group(2))
                rows.extend(self._wrap_inline_rows(spans, heading=level, max_width=max_width))
                i += 1
                continue
            quote_match = re.match(r"^>\s?(.*)$", stripped)
            if quote_match:
                spans = parse_markdown_inline(quote_match.group(1), frozenset({"italic"}))
                rows.extend(self._wrap_inline_rows(spans, prefix="▎ ", prefix_color=ORANGE_DARK, max_width=max_width))
                i += 1
                continue
            bullet_match = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
            if bullet_match:
                level = len(bullet_match.group(1).replace("\t", "  ")) // 2
                prefix = "  " * level + "• "
                spans = parse_markdown_inline(bullet_match.group(2))
                rows.extend(self._wrap_inline_rows(spans, prefix=prefix, max_width=max_width))
                i += 1
                continue
            num_match = re.match(r"^(\s*)(\d+[.)])\s+(.*)$", line)
            if num_match:
                level = len(num_match.group(1).replace("\t", "  ")) // 2
                prefix = "  " * level + num_match.group(2) + " "
                spans = parse_markdown_inline(num_match.group(3))
                rows.extend(self._wrap_inline_rows(spans, prefix=prefix, prefix_color=ORANGE_LIGHT, max_width=max_width))
                i += 1
                continue
            spans = parse_markdown_inline(line)
            rows.extend(self._wrap_inline_rows(spans, max_width=max_width))
            i += 1
        self._md_rows = rows
        self._md_max_width = 0
        for row in rows:
            width = sum(seg[1].measure(seg[0]) for seg in row["segments"])
            self._md_max_width = max(self._md_max_width, width)

    def _bubble_lines(self):
        self._ensure_markdown_layout()
        return ["".join(seg[0] for seg in row["segments"]) for row in self._md_rows]

    def _bubble_clearance(self):
        return 12 * SPRITE_CELL + SPRITE_BOTTOM_MARGIN + 4 + FESTIVE_HEADROOM

    def _activity_zone(self):
        if not self.activity_kind:
            return 0
        extra = TYPING_SCENE_HEADROOM if self.activity_kind == "tool" else 0
        # Use the layout target, never the per-frame eased height: letting the
        # eased value size the window resized the whole frame on every tick.
        cloud_h = self._cloud_layout()["target_h"]
        return 8 + cloud_h + CLOUD_THOUGHT_H + extra

    def _overhead(self):
        return BUBBLE_TOP + 18 + 9 + self._activity_zone() + self._bubble_clearance()

    def _max_root_height(self):
        return max(CANVAS_H, self.root.winfo_screenheight() - 48)

    def _bubble_metrics(self):
        self._ensure_markdown_layout()
        rows = self._md_rows
        if not rows:
            return [], 0, False, False, 100
        max_content_h = max(40, self._max_root_height() - self._overhead())
        total = len(rows)
        start = max(0, min(total - 1, self.caption_scroll))
        visible = []
        used = 0
        index = start
        while index < total:
            rh = rows[index]["height"]
            if visible and used + rh > max_content_h:
                break
            visible.append(rows[index])
            used += rh
            index += 1
        if not visible:
            visible = [rows[start]]
            used = rows[start]["height"]
        has_above = start > 0
        has_below = index < total
        bw = min(self.window_w - 16, max(100, int(self._md_max_width) + 28))
        return visible, used, has_above, has_below, bw

    def _target_height(self):
        if not self.caption and not self._recent_prompts:
            if self.activity_kind:
                return max(CANVAS_H, self._activity_zone() + self._bubble_clearance())
            return CANVAS_H
        self._ensure_markdown_layout()
        total_h = sum(row["height"] for row in self._md_rows)
        if not total_h:
            return CANVAS_H
        max_root = self._max_root_height()
        overhead = self._overhead()
        if total_h > max(40, max_root - overhead):
            return max_root
        return max(CANVAS_H, total_h + overhead)

    def _desired_window_width(self):
        screen_w = int(self.root.winfo_screenwidth())
        max_w = max(CANVAS_W, min(CANVAS_W_MAX, screen_w - 40))
        desired = CANVAS_W
        caption = self._display_caption()
        if caption:
            length = len(caption)
            line_count = caption.count("\n") + 1
            if length >= 700 or line_count >= 18:
                desired = CANVAS_W_MAX
            elif length >= 360 or line_count >= 10:
                desired = 540
        if self.activity_kind:
            # A wide thought cloud needs room: the sprite keeps its right margin,
            # so the extra width is added on the left.
            desired = max(desired, int(math.ceil(self._cloud_layout()["target_w"])) + 16)
        return min(desired, max_w)

    def _sprite_center_x(self):
        # Mascot stays anchored at the same screen position even when the output
        # window widens to the left; it always keeps the original right margin.
        return self.window_w - CANVAS_W // 2

    def _resize_window_to_content(self):
        target_w = self._desired_window_width()
        target_h = int(round(self._target_height()))
        if target_w == self.window_w and target_h == self.window_h:
            return
        x = self.root.winfo_x()
        bottom = self.root.winfo_y() + self.window_h
        old_w = self.window_w
        if target_w != self.window_w:
            self.window_w = target_w
            x = max(8, x + old_w - target_w)
            self.canvas.configure(width=target_w)
            self._md_layout_dirty = True
            self._bubble_dirty = True
            target_h = int(round(self._target_height()))
        self.window_h = target_h
        self.canvas.configure(height=target_h)
        y = max(0, bottom - target_h)
        if self._move_origin is not None:
            x, y = self._moved_window_origin(target_w, target_h)
        self.root.geometry(f"{self.window_w}x{target_h}+{x}+{y}")
        self._bubble_dirty = True
        if self.input_window is not None:
            self._position_input_window()

    def _on_wheel(self, event):
        self._ensure_markdown_layout()
        rows = self._md_rows
        if len(rows) <= 1:
            return
        step = -1 if event.delta > 0 else 1
        new_scroll = max(0, min(len(rows) - 1, self.caption_scroll + step * 2))
        if new_scroll != self.caption_scroll:
            self.caption_scroll = new_scroll
            self._bubble_dirty = True
            self._render()

    def _sprite_center_y(self):
        return self.window_h - (7 * SPRITE_CELL + SPRITE_BOTTOM_MARGIN)

    # ----- New Year / Christmas festive layer -------------------------------

    def _festive_pick(self, bucket):
        """Deterministic pseudo-random set for a time bucket (never repeats the previous one)."""
        salt = getattr(self, "_festive_salt", 0)
        cache = getattr(self, "_festive_cache", None)
        if cache is None or getattr(self, "_festive_cache_salt", None) != salt:
            cache = {0: random.Random(salt + 7).randrange(FESTIVE_SETS)}
            self._festive_cache = cache
            self._festive_cache_salt = salt
        prev = 0
        for b in range(bucket + 1):
            if b in cache:
                prev = cache[b]
                continue
            rng = random.Random(salt + b * 1000003 + 7)
            # Draw among FESTIVE_SETS - 1 options and skip over the previous
            # set, so the same look never plays twice in a row.
            choice = rng.randrange(FESTIVE_SETS - 1)
            if choice >= prev:
                choice += 1
            cache[b] = choice
            prev = choice
        return prev

    def _festive_set(self, t):
        """Active festive effect set (0..4), picked at random every FESTIVE_CYCLE.

        PI_DESKTOP_FESTIVE=0 disables the festive layer; PI_DESKTOP_FESTIVE_SET=N
        pins one set for previews/tests.
        """
        if os.environ.get("PI_DESKTOP_FESTIVE", "1").strip().lower() in ("0", "off", "false", "no"):
            return -1
        override = os.environ.get("PI_DESKTOP_FESTIVE_SET", "").strip()
        if override.isdigit():
            return int(override) % FESTIVE_SETS
        return self._festive_pick(int(t / FESTIVE_CYCLE))

    @staticmethod
    def _festive_energy(state):
        return {"listening": 1.35, "speaking": 1.25, "thinking": 0.88}.get(state, 1.0)

    def _pixel_star(self, rect, x, y, arm, color, core="#FFF6ED"):
        w = max(0.16, arm * 0.34)
        rect(x - arm, y - w, x + arm, y + w, color)
        rect(x - w, y - arm, x + w, y + arm, color)
        c = max(0.2, arm * 0.52)
        rect(x - c, y - c, x + c, y + c, core)

    def _pixel_firework(self, rect, x, y, radius, colors, phase):
        dots = 12
        size = max(0.16, 0.40 - radius * 0.035)
        for k in range(dots):
            ang = k * (math.tau / dots) + phase
            dx, dy = math.cos(ang) * radius, math.sin(ang) * radius * 0.86
            col = colors[k % len(colors)]
            rect(x + dx - size, y + dy - size, x + dx + size, y + dy + size, col)
            if radius > 1.6:
                dx2, dy2 = dx * 0.55, dy * 0.55
                s2 = size * 0.7
                rect(x + dx2 - s2, y + dy2 - s2, x + dx2 + s2, y + dy2 + s2, col)

    def _draw_santa_hat(self, rect, t, energy=1.0):
        """Blocky pixel Santa hat perched on the mascot's head (cell units)."""
        wob = math.sin(t * 2.1 * energy)
        steps = 6
        step_h = 0.56
        base_x0, base_x1 = 2.2, 13.8
        base_y = -1.35
        tip_x, tip_y = (base_x0 + base_x1) / 2.0, base_y - steps * step_h
        for i in range(steps):
            f = i / (steps - 1)
            y1 = base_y - i * step_h
            y0 = y1 - step_h - 0.02
            left = base_x0 + (4.2 * f + 0.5 * f * f)
            right = base_x1 - 4.5 * f
            lean = 2.7 * (f ** 1.7) * (1.0 + 0.10 * wob)
            x0, x1 = left + lean, right + lean
            if x1 - x0 < 0.7:
                x1 = x0 + 0.7
            rect(x0, y0, x1, y1, FESTIVE_RED)
            fold = min(0.85, (x1 - x0) * 0.30)
            rect(x0, y0, x0 + fold, y1, FESTIVE_RED_DK)
            if x1 - x0 > 1.7:
                rect(x0 + fold + 0.25, y0, min(x1, x0 + fold + 0.85), y0 + 0.20, FESTIVE_RED_HI)
            if i == steps - 1:
                tip_x, tip_y = (x0 + x1) / 2.0, y0
        # White fur brim: blocky rounded ends, bottom shade and top highlight.
        rect(2.0, -1.75, 14.0, 0.25, FESTIVE_FUR)
        rect(1.6, -1.45, 14.4, -0.05, FESTIVE_FUR)
        rect(2.3, -0.15, 13.7, 0.25, FESTIVE_FUR_DK)
        rect(2.4, -1.70, 13.6, -1.42, "#FFFFFF")
        # Fluffy pom-pom swinging at the floppy tip.
        px_ = tip_x + 0.35 * wob
        py_ = tip_y - 0.55
        r = 1.05
        rect(px_ - r * 0.82, py_ - r, px_ + r * 0.82, py_ + r, FESTIVE_FUR)
        rect(px_ - r, py_ - r * 0.72, px_ + r, py_ + r * 0.72, FESTIVE_FUR)
        rect(px_ - r * 0.55, py_ + r * 0.50, px_ + r * 0.55, py_ + r * 0.82, FESTIVE_FUR_DK)
        rect(px_ - r * 0.55, py_ - r * 0.62, px_ - r * 0.05, py_ - r * 0.12, "#FFFFFF")

    def _draw_new_year_marquee(self, rect, t):
        """Little pixel neon "2027" sign floating left of the mascot."""
        bob = 0.22 * math.sin(t * 1.7)
        x0, y0 = -12.9, 0.6 + bob
        w, h = 9.6, 4.4
        x1, y1 = x0 + w, y0 + h
        rect(x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3, "#1A1418")
        rect(x0, y0, x1, y1, "#2B1B24")
        rect(x0, y0, x1, y0 + 0.24, "#F72585")
        rect(x0, y1 - 0.24, x1, y1, "#F72585")
        rect(x0, y0, x0 + 0.24, y1, "#F72585")
        rect(x1 - 0.24, y0, x1, y1, "#F72585")
        # Blinking bulb dots along the top edge.
        for k in range(5):
            on = (int(t * 6.0) + k) % 3 == 0
            bx_ = x0 + 0.9 + k * 1.9
            rect(bx_, y0 + 0.05, bx_ + 0.32, y0 + 0.37, "#FFF6ED" if on else "#7A4B5C")
        digit_cols = ("#FFD166", "#FF6B9A", "#8FE3D0", "#FFF6ED")
        scale, gap = 0.60, 0.35
        text = "2027"
        width = len(text) * 3 * scale + (len(text) - 1) * gap
        dx0 = x0 + (w - width) / 2.0
        dy0 = y0 + (h - 5 * scale) / 2.0 + 0.08
        for di, ch in enumerate(text):
            rows = DIGIT_PX[ch]
            glow = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 4.2 - di * 1.1))
            col = _mix_hex("#4A2B3A", digit_cols[di % len(digit_cols)], glow)
            for ry, row in enumerate(rows):
                for rx, bit in enumerate(row):
                    if bit == "1":
                        px0 = dx0 + di * (3 * scale + gap) + rx * scale
                        py0 = dy0 + ry * scale
                        rect(px0, py0, px0 + scale * 0.92, py0 + scale * 0.92, col)
        self._pixel_star(rect, x1 - 0.75, y0 + 0.15, 0.55, FESTIVE_GOLD)

    def _streamers(self, rect, t, energy, front=True):
        specs = ((-3.5, -0.4, "#F72585", 1.0), (19.6, 0.0, "#4EA8DE", 0.85), (-2.9, 2.6, "#FFD166", 1.15))
        for k, (xu, ytop, col, speed) in enumerate(specs):
            segs = 15
            for j in range(segs):
                v = ytop + j * 0.55
                if v > 11.6:
                    break
                wave = math.sin(t * 2.2 * speed * energy + j * 0.7 + k * 1.3) * 0.44
                xx = xu + wave
                rect(xx, v, xx + 0.4, v + 0.44, col)

    def _draw_festive_back(self, rect, t, idx, state):
        """Festive pixels drawn behind the mascot (stars, fireworks, comets)."""
        if idx < 0:
            return
        energy = self._festive_energy(state)
        for cx_, cy_, ph, ci in FESTIVE_SPARKLES:
            pulse = 0.5 + 0.5 * math.sin(t * 3.4 * energy + ph)
            arm = 0.18 + 0.82 * (pulse ** 2)
            self._pixel_star(rect, cx_, cy_, arm, FESTIVE_COLORS[ci])
        if idx == 2:
            # Fireworks finale: bursts flanking the mascot keep re-launching.
            cycle = 2.6 / energy
            bursts = (
                (-4.8, -1.2, ("#FFD166", "#FF6B9A", "#FFF6ED")),
                (20.4, 0.0, ("#8FE3D0", "#FFD166", "#F72585")),
            )
            for side, (bx_, by_, colors) in enumerate(bursts):
                local = ((t + side * cycle * 0.5) % cycle) / cycle
                if local < 0.74:
                    f = local / 0.74
                    if f < 0.86:
                        radius = 0.5 + 3.3 * (1.0 - (1.0 - f) ** 2)
                        self._pixel_firework(rect, bx_, by_, radius, colors, 0.3 + side)
        elif idx == 4:
            # Shooting stars streaking diagonally behind the mascot.
            period = 3.8 / energy
            for k in range(2):
                local = ((t + k * period * 0.5) % period) / period
                if local < 0.48:
                    f = local / 0.48
                    sx = -5.8 + f * 26.8
                    sy = -4.9 + f * 5.4
                    for j in range(6):
                        tj = j / 5.0
                        x = sx - tj * 1.9
                        y = sy - tj * 0.38
                        s = 0.52 - tj * 0.26
                        rect(x, y, x + s, y + s * 0.8,
                             "#FFF6ED" if j == 0 else _mix_hex("#4A2B3A", FESTIVE_GOLD, 1.0 - tj * 0.75))

    def _draw_festive_front(self, rect, t, idx, state):
        """Festive pixels drawn in front of the mascot (snow, confetti, marquee)."""
        if idx < 0:
            return
        energy = self._festive_energy(state)
        if idx == 0:
            # Snowfall & twinkle: slow pixel snowflakes drifting past.
            for i in range(18):
                sp = 0.9 + (i % 5) * 0.22
                v = -5.4 + ((t * sp * energy + i * 2.7) % 17.5)
                u = -3.4 + (i * 5.83) % 23.2 + math.sin(t * 1.4 + i * 1.7) * 0.6
                s = 0.20 + 0.07 * (i % 3)
                rect(u, v, u + s, v + s, "#FFFFFF" if i % 4 else "#BFE3FF")
        elif idx == 1:
            # Confetti party: tumbling rainbow pieces raining around the figure.
            for i in range(24):
                sp = 2.2 + (i % 5) * 0.55
                v = -5.2 + ((t * sp * energy + i * 1.9) % 18.0)
                u = -3.4 + (i * 7.31) % 23.0 + math.sin(t * 2.0 + i * 1.3) * 0.55
                col = FESTIVE_COLORS[i % len(FESTIVE_COLORS)]
                flip = abs(math.sin(t * 5.2 * energy + i * 1.1))
                w = 0.30 + 0.55 * flip
                rect(u, v, u + w, v + 0.42, col)
        elif idx == 2:
            # Glowing embers drifting in front of the fireworks.
            for i in range(8):
                v = -4.8 + ((t * (1.1 + i * 0.17) * energy + i * 2.3) % 16.0)
                u = -3.0 + (i * 8.1) % 22.0 + math.sin(t * 1.8 + i) * 0.4
                rect(u, v, u + 0.26, v + 0.26, "#FFE9A8" if i % 2 else "#FFB3C7")
        elif idx == 3:
            self._draw_new_year_marquee(rect, t)
            for i in range(12):
                sp = 1.8 + (i % 4) * 0.5
                v = -5.0 + ((t * sp * energy + i * 2.1) % 17.0)
                u = -3.2 + (i * 9.17) % 22.8 + math.sin(t * 1.9 + i) * 0.5
                flip = abs(math.sin(t * 4.6 * energy + i * 1.4))
                rect(u, v, u + 0.28 + 0.45 * flip, v + 0.34, FESTIVE_GOLD if i % 2 else "#FFF6ED")
        elif idx == 4:
            self._streamers(rect, t, energy)

    def _draw_sprite(self, cx, cy):
        """Animated Clawd-style pixel figure with a soft drop/cast shadow."""
        s = self.state
        t = self.phase
        cell = SPRITE_CELL
        body_w, body_h = 16 * cell, 10 * cell
        bx = cx - body_w / 2
        leg_cols = (2, 5, 10, 13)

        # Tool use gets a dedicated crisp pixel-art desk scene seen from behind
        # the mascot, looking over its shoulder toward the monitor.
        if s == "thinking" and self.activity_kind == "tool":
            self._draw_typing_scene(cx, cy, t)
            return

        # Motion curves: bob (negative = up), horizontal sway, limb lifts, blink.
        sway = 0.0
        lift_left = lift_right = 0.0
        leg_dy = [0.0, 0.0, 0.0, 0.0]
        bob = 0.0
        if s == "idle":
            bob = -0.7 * math.sin(t * 1.8)
            sway = 0.45 * math.sin(t * 1.0)
            lift_left = -0.35 * cell * (0.5 + 0.5 * math.sin(t * 1.6))
            lift_right = -0.35 * cell * (0.5 + 0.5 * math.sin(t * 1.6 + math.pi))
        elif s == "listening":
            bob = -abs(math.sin(t * 2.2)) * 1.8
            sway = 0.6 * math.sin(t * 1.4)
            speed = 3.2
            lift_left = -0.7 * cell * max(0.0, math.sin(t * speed))
            lift_right = -0.7 * cell * max(0.0, math.sin(t * speed + math.pi))
        elif s == "thinking":
            if self.activity_kind == "tool":
                # Seated at the desk: calm posture, only a tiny typing bob.
                bob = -abs(math.sin(t * 3.0)) * 0.6
                sway = 0.25 * math.sin(t * 1.8)
                lift_left = 0.0
                lift_right = 0.0
            else:
                # Pondering on the toilet: calm seated pose.
                bob = -abs(math.sin(t * 1.3)) * 0.4
                sway = 0.25 * math.sin(t * 1.0)
                lift_left = 0.0
                lift_right = 0.0
        else:  # speaking
            bob = -abs(math.sin(t * 3.2)) * 1.4
            sway = 0.5 * math.sin(t * 2.2)
            lift_left = -0.8 * cell * (0.5 + 0.5 * math.sin(t * 4.5))
            lift_right = -0.8 * cell * (0.5 + 0.5 * math.sin(t * 4.5 + math.pi))

        bx += sway
        by = cy - body_h / 2 + bob
        top = cy - 5 * cell

        # New Year / Christmas layer: festive pixels use the same cell grid, with
        # (0,0) at the body's top-left corner, so the hat and effects stay crisp
        # and track the mascot's bob/sway.
        festive_idx = self._festive_set(t)
        festive_energy = self._festive_energy(s)

        def frect(u0, v0, u1, v1, fill, _bx=bx, _by=by, _cell=cell):
            self.canvas.create_rectangle(
                _bx + u0 * _cell, _by + v0 * _cell, _bx + u1 * _cell, _by + v1 * _cell,
                fill=fill, outline="", tags=("sprite", "festive"),
            )

        self._draw_festive_back(frect, t, festive_idx, s)

        # Shadows: soft oval under the feet plus a cast silhouette behind the body.
        foot_y = cy + 5 * cell + 2 * cell
        lift = max(0.0, -bob)
        shrink = min(0.35, lift / 26.0)
        shadow_cx = cx + sway * 0.35
        oval_specs = ((1.04, "#16110F", "gray50"), (0.84, "#211A16", "gray50"), (0.60, "#2E2520", "gray50"))
        for factor, color, stipple in oval_specs:
            rx = body_w * 0.72 * factor * (1.0 - shrink)
            ry = 1.55 * cell * (1.0 - shrink * 0.6)
            self.canvas.create_oval(
                shadow_cx - rx, foot_y - ry * 0.45, shadow_cx + rx, foot_y + ry,
                fill=color, outline="", stipple=stipple, tags=("sprite",),
            )
        shadow_dx, shadow_dy = 1.1 * cell, 1.35 * cell
        self.canvas.create_rectangle(
            bx - 2 * cell + shadow_dx, by + 5 * cell + shadow_dy,
            bx - 0.0 + shadow_dx, by + 8 * cell + shadow_dy,
            fill="#171210", outline="", stipple="gray50", tags=("sprite",),
        )
        self.canvas.create_rectangle(
            bx + body_w + shadow_dx, by + 5 * cell + shadow_dy,
            bx + body_w + 2 * cell + shadow_dx, by + 8 * cell + shadow_dy,
            fill="#171210", outline="", stipple="gray50", tags=("sprite",),
        )
        self.canvas.create_rectangle(
            bx + shadow_dx, by + shadow_dy, bx + body_w + shadow_dx, by + body_h + shadow_dy,
            fill="#171210", outline="", stipple="gray50", tags=("sprite",),
        )

        # While pondering the mascot sits on a little toilet like a famous thinker.
        # (The tool/typing pose is drawn earlier as a full pixel-art scene.)
        pondering = s == "thinking"
        if pondering:
            self._draw_toilet(bx, by, body_w, cell, foot_y)

        # Four short legs under the body; pairs tap in alternation when active.
        for i, col in enumerate(leg_cols):
            lx = bx + col * cell
            ly = by + body_h - 2 + leg_dy[i]
            self.canvas.create_rectangle(lx, ly, lx + 2 * cell, ly + 2 * cell, fill=ORANGE, outline="", tags=("sprite",))

        # Stubby crab arms stay short in every pose. (While a tool runs the
        # arms are drawn by the desk scene instead.)
        arm_w, arm_h = 2 * cell, 3 * cell
        arm_y = by + 5 * cell
        self.canvas.create_rectangle(
            bx - arm_w, arm_y + lift_left, bx, arm_y + arm_h + lift_left,
            fill=ORANGE, outline="", tags=("sprite",),
        )
        self.canvas.create_rectangle(
            bx + body_w, arm_y + lift_right, bx + body_w + arm_w, arm_y + arm_h + lift_right,
            fill=ORANGE, outline="", tags=("sprite",),
        )

        # Flat orange body.
        self.canvas.create_rectangle(bx, by, bx + body_w, by + body_h, fill=ORANGE, outline="", tags=("sprite",))

        # Two tall black eyes with blink and state-dependent gaze/squint.
        look = 0.0
        if s == "thinking":
            if pondering:
                look = 0.35 * cell * math.sin(t * 1.1)
            else:
                look = 1.2 * math.sin(t * 2.0)
        eye_y = by + 3 * cell
        eye_w = max(6.0, 1.35 * cell)
        eye_h = 4 * cell + 2
        blink_cycle = (t * 0.9) % 4.4
        blinking = blink_cycle > 4.22 and s in ("idle", "thinking")
        if blinking:
            eye_h = max(2.0, 0.55 * cell)
        elif s == "listening":
            eye_h += 2.0
        elif s == "speaking":
            eye_h = max(4 * cell - 4, 0.7 * eye_h)
        margin = 3.3 * cell
        for ex in (bx + margin + look, bx + body_w - margin - eye_w + look):
            self.canvas.create_rectangle(ex, eye_y, ex + eye_w, eye_y + eye_h, fill=EYE, outline="", tags=("sprite",))
            if eye_h > 2.2 * cell:
                self.canvas.create_rectangle(
                    ex + 0.28 * eye_w, eye_y + 0.18 * eye_h, ex + 0.52 * eye_w, eye_y + 0.38 * eye_h,
                    fill=BUBBLE_FG, outline="", tags=("sprite",),
                )

        # Earmuffs clearly indicate that voice capture is disabled.
        if not self.capture_enabled:
            cup_w = 1.8 * cell
            cup_h = 3.6 * cell
            cup_y = by + 1.35 * cell
            left_x = bx - 0.9 * cell
            right_x = bx + body_w - 0.9 * cell
            band_y = by - 0.4 * cell
            # Headband arc over the top of the head.
            self.canvas.create_arc(
                bx - 0.5 * cell, by - 2.4 * cell,
                bx + body_w + 0.5 * cell, by + 2.6 * cell,
                start=15, extent=150, style="arc", outline="#4F8EB3",
                width=max(2, int(round(0.7 * cell))), tags=("sprite", "earmuff"),
            )
            self.canvas.create_rectangle(
                bx + 0.7 * cell, band_y, bx + 2.2 * cell, band_y + 0.55 * cell,
                fill="#4F8EB3", outline="", tags=("sprite", "earmuff"),
            )
            self.canvas.create_rectangle(
                bx + body_w - 2.2 * cell, band_y, bx + body_w - 0.7 * cell, band_y + 0.55 * cell,
                fill="#4F8EB3", outline="", tags=("sprite", "earmuff"),
            )
            for side in ("left", "right"):
                x0 = left_x if side == "left" else right_x
                self.canvas.create_rectangle(
                    x0, cup_y, x0 + cup_w, cup_y + cup_h,
                    fill="#4F8EB3", outline="#27495E", width=1, tags=("sprite", "earmuff"),
                )
                pad_x0 = x0 + (0.32 * cell if side == "left" else 0.62 * cell)
                self.canvas.create_rectangle(
                    pad_x0, cup_y + 0.45 * cell, pad_x0 + 0.86 * cell, cup_y + cup_h - 0.45 * cell,
                    fill="#2E4F63", outline="", tags=("sprite", "earmuff"),
                )

        # Festive Santa hat sits on top of the head (over the earmuff band).
        self._draw_santa_hat(frect, t, festive_energy)

        # Soft glow around the feet in bright states.
        if s in ("listening", "speaking"):
            self.canvas.create_oval(
                cx - body_w * 0.68, foot_y - 1.6 * cell, cx + body_w * 0.68, foot_y + 1.2 * cell,
                outline=ORANGE_DARK, width=1, tags=("sprite",),
            )

        # State accents.
        if s == "listening":
            self._draw_sound_wave(
                bx + body_w + arm_w + 4, by + 4.2 * cell, t, speaking=False,
            )
        elif s == "thinking" and not pondering:
            for i in range(3):
                dx = int((t * 6 + i * 6) % 28)
                self.canvas.create_rectangle(
                    bx + body_w / 2 - 14 + dx, top - 11,
                    bx + body_w / 2 - 11 + dx, top - 8,
                    fill=ORANGE_LIGHT, outline="", tags=("sprite",),
                )
            # Small orbiting dots around the head.
            orbit_r = 5.0 * cell
            orbit_speed = 1.2
            for i in range(3):
                angle = t * orbit_speed + i * 2.094
                ox = cx + math.cos(angle) * orbit_r
                oy = top - 0.75 * cell + math.sin(angle) * 0.9 * cell
                self.canvas.create_oval(ox - 1.4, oy - 1.4, ox + 1.4, oy + 1.4, fill=ORANGE_LIGHT, outline="", tags=("sprite",))
        elif s == "speaking":
            self._draw_sound_wave(
                bx + body_w + arm_w + 4, by + 5 * cell, t, speaking=True,
            )

        self._draw_festive_front(frect, t, festive_idx, s)

    def _draw_toilet(self, bx, by, body_w, cell, foot_y):
        """Simple porcelain toilet for the pondering pose."""
        ceramic = "#EDE7DE"
        ceramic_shade = "#CFC7BC"
        outline = "#9E958A"
        seat_y = by + 10.1 * cell
        # Tank behind the mascot on the left.
        tank_x0 = bx - 3.0 * cell
        tank_x1 = bx - 0.6 * cell
        self.canvas.create_rectangle(
            tank_x0, by + 3.4 * cell, tank_x1, seat_y,
            fill=ceramic, outline=outline, width=1, tags=("sprite", "toilet"),
        )
        self.canvas.create_rectangle(
            tank_x0 - 0.3 * cell, by + 2.3 * cell, tank_x1 + 0.3 * cell, by + 3.1 * cell,
            fill=ceramic_shade, outline=outline, width=1, tags=("sprite", "toilet"),
        )
        self.canvas.create_rectangle(
            tank_x1 - 0.9 * cell, by + 2.7 * cell, tank_x1 - 0.3 * cell, by + 3.15 * cell,
            fill="#B9B0A8", outline="", tags=("sprite", "toilet"),
        )
        # Seat rim and bowl below the seated mascot.
        self.canvas.create_rectangle(
            bx - 0.6 * cell, seat_y, bx + body_w + 0.6 * cell, seat_y + 0.9 * cell,
            fill=ceramic_shade, outline=outline, width=1, tags=("sprite", "toilet"),
        )
        bowl_top = seat_y + 0.8 * cell
        self.canvas.create_polygon(
            bx + 0.2 * cell, bowl_top, bx + body_w - 0.2 * cell, bowl_top,
            bx + body_w - 2.0 * cell, foot_y - 0.8 * cell, bx + 2.0 * cell, foot_y - 0.8 * cell,
            fill=ceramic, outline=outline, width=1, smooth=True, tags=("sprite", "toilet"),
        )
        self.canvas.create_rectangle(
            bx + 1.7 * cell, foot_y - 1.0 * cell, bx + body_w - 1.7 * cell, foot_y,
            fill=ceramic_shade, outline=outline, width=1, tags=("sprite", "toilet"),
        )

    def _draw_typing_scene(self, cx, cy, t):
        """Chunky pixel-art desk scene drawn on the mascot's own pixel grid.

        The mascot sits on a chair in a three-quarter turn toward a monitor on
        the right, face still visible, tapping a keyboard with short stubby
        arms. Every shape is a hard-edged rectangle laid out in half-cell units
        (u = SPRITE_CELL / 2), so the seated mascot keeps exactly the same
        proportions, palette and blockiness as the standing sprite.
        """
        cell = SPRITE_CELL
        u = cell / 2.0
        ox, oy = int(round(cx)), int(round(cy))
        c = self.canvas

        def px(x0, y0, x1, y1, fill, *extra):
            return c.create_rectangle(
                ox + round(x0 * u), oy + round(y0 * u),
                ox + round(x1 * u), oy + round(y1 * u),
                fill=fill, outline="", tags=("sprite", "typing") + extra,
            )

        command = self.tool_name.lower() in (
            "bash", "shell", "exec", "terminal", "powershell", "run_command",
        )

        wood, wood_hi, wood_dk = "#8A5A3B", "#B0764B", "#4A2F1F"
        floor_shadow = "#16110F"
        bezel, bezel_hi, bezel_dk = "#3B302A", "#5C4B40", "#241C18"
        screen, title_bar = "#0F1820", "#1A2530"

        # --- Floor shadows: chunky blocks, no soft edges. ---
        px(-29, 17, 21, 18.5, floor_shadow)
        px(21, 17, 75, 18.5, floor_shadow)

        # --- Chair behind the mascot: backrest, seat, legs. ---
        px(-27, -14, -19, 9, wood)
        px(-27, -14, -26, 9, wood_hi)
        px(-27, -16, -19, -14, wood_hi)
        px(-27, -5, -19, -4, wood_dk)
        px(-25, 9, 19, 12, wood)
        px(-25, 9, 19, 10, wood_hi)
        px(-25, 11, 19, 12, wood_dk)
        px(-24, 12, -20, 17, wood_dk)
        px(13, 12, 17, 17, wood_dk)

        # --- Desk: slab, front lip, legs and a strip of screen light. ---
        px(18, 2, 74, 5, wood)
        px(18, 2, 74, 3, wood_hi)
        px(18, 5, 74, 7, wood_dk)
        px(24, 7, 28, 17, wood_dk)
        px(66, 7, 70, 17, wood_dk)
        px(50, 2, 70, 3, "#C08A63")

        # --- Monitor on a short stand, screen toward the viewer. ---
        px(52, 0, 66, 2, bezel)
        px(52, 0, 66, 1, bezel_hi)
        px(56, -3, 60, 0, bezel)
        px(44, -29, 72, -3, bezel_dk)
        px(45, -28, 71, -4, bezel)
        px(45, -28, 71, -27, bezel_hi)
        px(46, -27, 70, -5, screen)
        px(46, -27, 70, -24, title_bar)
        px(48, -26, 50, -25, "#D97757")
        px(51, -26, 53, -25, "#E7C28B")
        px(54, -26, 56, -25, "#8FC1B5")
        px(66, -4, 68, -3, ORANGE_LIGHT if int(t * 2.0) % 2 == 0 else ORANGE_DARK)

        # Scrolling chunky code bars; the last row types out with a cursor.
        c1, c2, c3 = "#F3D9BD", "#F09A7C", "#8FC1B5"
        c4, c5, c6 = "#6E8FA8", "#6A5B50", "#E7B36A"
        patterns = (
            ((0, 5, c2), (6, 8, c1), (15, 4, c3)),
            ((0, 3, c4), (4, 7, c1), (12, 9, c6)),
            ((0, 8, c3), (9, 4, c1), (14, 6, c2)),
            ((0, 4, c6), (5, 10, c1), (16, 4, c4)),
            ((0, 7, c2), (8, 3, c1), (12, 9, c3)),
            ((0, 6, c4), (7, 8, c1), (16, 4, c3)),
            ((0, 9, c3), (10, 5, c2), (16, 4, c5)),
        )
        shift = int(t * 1.7) % len(patterns)
        cursor_x = 48
        for row in range(5):
            ry = -22 + row * 3
            segs = patterns[(shift + row) % len(patterns)]
            active_row = row == 4
            start_x = 51 if (active_row and command) else 48
            total = max(dx + w for dx, w, _ in segs)
            if active_row:
                limit = min(total, 4 + int((t * 9.0) % (total + 5)))
                cursor_x = min(start_x + limit + 1, 68)
            else:
                limit = None
            for dx, w, color in segs:
                x0 = start_x + dx
                x1 = x0 + w
                if limit is not None:
                    if x0 >= start_x + limit:
                        continue
                    x1 = min(x1, start_x + limit)
                if x1 > start_x:
                    px(x0, ry, x1, ry + 2, color)
        if int(t * 5.0) % 2 == 0:
            px(cursor_x, -10, cursor_x + 2, -8, ORANGE_LIGHT)
        if command:
            c.create_text(
                ox + round(48 * u), oy + round(-9 * u), text=">", anchor="w",
                fill=ORANGE_LIGHT, font=("Consolas", 7, "bold"),
                tags=("sprite", "typing", "monitor"),
            )

        # --- Keyboard: two chunky key rows in perspective. ---
        px(19, -6, 46, 2, "#2A211C")
        tap_l = int(abs(math.sin(t * 13.0)) * 2.99)
        tap_r = int(abs(math.sin(t * 13.0 + math.pi)) * 2.99)
        hand_l = (21, -9 + min(tap_l, 1))   # far claw hovering over the far row
        hand_r = (23, -5 + min(tap_r, 1))   # near claw hovering over the near row
        key_lit = "#FFE2A8"
        tick = int(t * 9.0)
        for i, (kx0, ky) in enumerate(((21, -5), (20, -1))):
            for col in range(6):
                kx = kx0 + col * 4
                lit = (tick * 7 + i * 31 + col * 17) % 19 == 0
                if tap_l > 0 and i == 0 and abs((kx + 1) - (hand_l[0] + 2)) <= 4:
                    lit = True
                if tap_r > 0 and i == 1 and abs((kx + 1) - (hand_r[0] + 2)) <= 4:
                    lit = True
                px(kx, ky, kx + 3, ky + 2, key_lit if lit else "#7A685B")

        # --- Festive New Year layer, drawn behind the seated mascot. ---
        bob = -1 if abs(math.sin(t * 6.5)) > 0.82 else 0
        by = -15 + bob
        festive_idx = self._festive_set(t)
        festive_energy = self._festive_energy("thinking")

        def frect(cu0, cv0, cu1, cv1, fill):
            # Cell units relative to the seated body's top-left (-16u, by).
            px(-16 + cu0 * 2, by + cv0 * 2, -16 + cu1 * 2, by + cv1 * 2, fill, "festive")

        self._draw_festive_back(frect, t, festive_idx, "thinking")

        # --- Mascot: identical proportions to the standing sprite, seated. ---
        # Far arm reaches forward from behind the body.
        px(12, -8, 21, -5, ORANGE, "arm")
        px(12, -6, 21, -5, ORANGE_DARK, "arm")
        # Legs resting on the chair seat.
        for lx in (-12, -6, 4, 10):
            px(lx, 5, lx + 4, 9, ORANGE)
        # Flat orange body.
        px(-16, by, 16, by + 20, ORANGE)
        # Eyes shifted toward the monitor: a three-quarter turn, face visible.
        look = 4
        blinking = (t * 0.9) % 4.4 > 4.22
        eye_h = 2 if blinking else 9
        eye_y = by + 6
        for ex in (-16 + 6.6 + look, 16 - 6.6 - 3 + look):
            px(ex, eye_y, ex + 3, eye_y + eye_h, EYE)
            if not blinking:
                px(ex + 1, eye_y + 2, ex + 2, eye_y + 4, BUBBLE_FG)

        # Earmuffs (blocky, matching the scene) when voice capture is off.
        if not self.capture_enabled:
            band, band_hi, band_dk = "#4F8EB3", "#76AFCB", "#27495E"
            px(-17, by - 3, 17, by, band)
            px(-17, by - 3, 17, by - 2, band_hi)
            px(-19, by - 1, -14, by + 8, band_dk)
            px(-18, by, -15, by + 7, band)
            px(-18, by, -15, by + 1, band_hi)
            px(14, by - 1, 19, by + 8, band_dk)
            px(15, by, 18, by + 7, band)
            px(15, by, 18, by + 1, band_hi)
            px(16, by + 2, 17, by + 6, "#2E4F63")

        # Festive Santa hat perched on the seated mascot's head.
        self._draw_santa_hat(frect, t, festive_energy)

        # --- Near arm in front of the body, plus both tapping claws. ---
        px(16, -4, 23, -1, ORANGE, "arm")
        px(16, -2, 23, -1, ORANGE_DARK, "arm")

        def claw(hx, hy):
            # Pincer: palm block plus two prongs with a clear gap between them.
            px(hx, hy, hx + 3, hy + 4, ORANGE, "hand")
            px(hx, hy, hx + 3, hy + 1, ORANGE_LIGHT, "hand")
            px(hx, hy + 3, hx + 3, hy + 4, ORANGE_DARK, "hand")
            px(hx + 3, hy, hx + 6, hy + 1, ORANGE_LIGHT, "hand")
            px(hx + 3, hy + 3, hx + 6, hy + 4, ORANGE_DARK, "hand")

        claw(*hand_l)
        claw(*hand_r)

        self._draw_festive_front(frect, t, festive_idx, "thinking")

    def _draw_sound_wave(self, ox, oy, t, speaking=False):
        """Layered ripple arcs emitted to the right of the mascot."""
        if speaking:
            specs = ((5.5, 62, "#F7B79E"), (10.5, 54, ORANGE_LIGHT), (15.5, 46, ORANGE))
            speed = 11.0
        else:
            specs = ((7.5, 78, "#F7B79E"), (14.0, 71, ORANGE_LIGHT), (20.5, 62, ORANGE))
            speed = 7.5
        for i, (r0, spread, color) in enumerate(specs):
            pulse = 0.5 + 0.5 * math.sin(t * speed - i * 1.25)
            r = r0 + 2.4 * pulse
            drift_y = math.sin(t * 3.2 - i * 0.7) * 1.0
            self.canvas.create_arc(
                ox - r, oy + drift_y - r, ox + r, oy + drift_y + r,
                start=-spread / 2, extent=spread, style="arc",
                outline=color, width=2, tags=("sprite",),
            )

    def _tagged(self, *args, **kwargs):
        kwargs["tags"] = ("bubble",)
        return getattr(self.canvas, args[0])(*args[1:], **kwargs)

    def _clean_cloud_text(self, text):
        """Flatten streamed text for the cloud: no fences/markdown, no newlines."""
        text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
        text = re.sub(r"[*_`#>]+", " ", text)
        text = " ".join(text.split())
        sliced = len(text) > CLOUD_TAIL_CHARS
        if sliced:
            text = text[-CLOUD_TAIL_CHARS:]
        return text, sliced

    def _wrap_cloud_text(self, text, font, max_width):
        """Pixel-accurate wrap; also breaks CJK/emoji runs and over-long tokens."""
        max_width = max(40.0, float(max_width))
        lines = []
        cur = ""

        def push():
            nonlocal cur
            lines.append(cur.rstrip())
            cur = ""

        for token, wide in _cloud_tokens(text):
            if token == " ":
                if cur and not cur.endswith(" "):
                    cur += " "
                continue
            sep = "" if (wide or not cur or cur.endswith(" ")) else " "
            candidate = cur + sep + token
            if font.measure(candidate) <= max_width:
                cur = candidate
                continue
            if cur.strip():
                push()
                candidate = token
                if font.measure(candidate) <= max_width:
                    cur = candidate
                    continue
            for ch in candidate:
                if cur and font.measure(cur + ch) > max_width:
                    push()
                cur += ch
        if cur.strip():
            lines.append(cur.rstrip())
        return lines or [""]

    def _cloud_body_lines(self, text, font, max_width):
        """Latest CLOUD_ROWS wrapped lines, prefixed with … when text was cut."""
        text, sliced = self._clean_cloud_text(text)
        if not text:
            return ["…"], False
        lines = self._wrap_cloud_text(text, font, max_width)
        truncated = sliced or len(lines) > CLOUD_ROWS
        kept = lines[-CLOUD_ROWS:]
        if truncated:
            first = kept[0].lstrip()
            while len(first) > 1 and font.measure("…" + first) > max_width:
                first = first[1:]
            kept[0] = "…" + first
        return kept, truncated

    def _thinking_lines(self):
        font = self._md_font(size=CLOUD_TEXT_SIZE)
        lines, _ = self._cloud_body_lines(
            self.activity_text or "", font, CLOUD_MAX_W - 2 * CLOUD_PAD_X
        )
        return lines

    def _cloud_layout(self):
        """Content-driven cloud metrics, cached per activity payload."""
        kind = self.activity_kind
        key = (kind, self.activity_text or "", self.tool_label or "", self.tool_detail or "")
        cached = self._cloud_layout_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        header_font = self._md_font(size=CLOUD_HEADER_SIZE, bold=True)
        body_font = self._md_font(size=CLOUD_TEXT_SIZE)
        inner_max = CLOUD_MAX_W - 2 * CLOUD_PAD_X
        tool = kind == "tool"
        if tool:
            header = self.tool_label or "Working"
            probe = f"| {header}..."
            raw = self.tool_detail or ""
        else:
            header = "Thinking"
            probe = f"{header}..."
            raw = self.activity_text or ""
        lines, truncated = self._cloud_body_lines(raw, body_font, inner_max)
        body_w = max(body_font.measure(line) for line in lines)
        if not tool:
            body_w += 8.0  # room for the caret
        needed_w = min(
            CLOUD_MAX_W,
            max(header_font.measure(probe), body_w) + 2 * CLOUD_PAD_X,
        )
        needed_clamped = min(CLOUD_MAX_W, max(CLOUD_MIN_W, needed_w))
        steps = math.ceil((needed_clamped - CLOUD_MIN_W) / CLOUD_WIDTH_STEP)
        target_w = min(CLOUD_MAX_W, CLOUD_MIN_W + steps * CLOUD_WIDTH_STEP)
        rows = min(CLOUD_ROWS, max(CLOUD_MIN_ROWS, len(lines)))
        bar_h = CLOUD_BAR_H if tool else 0
        target_h = (
            CLOUD_PAD_TOP + CLOUD_HEADER_H + CLOUD_GAP
            + rows * CLOUD_LINE_H + CLOUD_PAD_BOTTOM + bar_h
        )
        layout = {
            "tool": tool,
            "header": header,
            "header_font": header_font,
            "body_font": body_font,
            "lines": lines,
            "truncated": truncated,
            "rows": rows,
            "needed_w": needed_w,
            "target_w": target_w,
            "target_h": target_h,
        }
        self._cloud_layout_cache = (key, layout)
        return layout

    def _cloud_bumps(self, w, h):
        """Base oval plus irregular puff lobes for a cloud of size w x h.

        The base is an oval (no straight edges) and the perimeter puffs differ
        in size and height, so the silhouette reads as a puffy thought cloud.
        Fixed fractional positions keep the shape stable while the dynamic cloud
        resizes, and every lobe stays inside the w x h frame.
        """
        margin = 2.0
        r = max(14.0, min(32.0, h * 0.30, w * 0.105))
        body = (w * 0.03, h * 0.14, w * 0.97, h * 0.95)
        bumps = []

        def add(cx, cy, k):
            rr = r * k
            cx = min(max(cx, margin + rr), max(margin + rr, w - margin - rr))
            cy = min(max(cy, margin + rr), max(margin + rr, h - margin - rr))
            bumps.append((cx - rr, cy - rr, cx + rr, cy + rr))

        # Top: uneven puffs, tallest around the middle-left.
        for fx, fy, k in ((0.17, 0.28, 0.92), (0.39, 0.21, 1.0),
                          (0.62, 0.25, 0.90), (0.84, 0.30, 0.86)):
            add(w * fx, h * fy, k)
        # Sides: one soft bulge each.
        for fx, fy, k in ((0.06, 0.58, 0.68), (0.94, 0.60, 0.72)):
            rr = r * k
            add(margin + rr if fx < 0.5 else w - margin - rr, h * fy, k)
        # Bottom: smaller puffs resting on a gently uneven underside.
        for fx, k in ((0.14, 0.64), (0.34, 0.72), (0.55, 0.66), (0.75, 0.70), (0.90, 0.58)):
            rr = r * k
            add(w * fx, h - margin - rr, k)
        return body, bumps, r

    def _draw_cloud_silhouette(self, x0, y0, w, h, fill, pad=0, offset=(0, 0)):
        tags = ("activity",)
        ox, oy = offset
        (bx0, by0, bx1, by1), bumps, _ = self._cloud_bumps(w, h)
        self.canvas.create_oval(
            x0 + bx0 - pad + ox, y0 + by0 - pad + oy,
            x0 + bx1 + pad + ox, y0 + by1 + pad + oy,
            fill=fill, outline="", tags=tags,
        )
        for a, b, c, d in bumps:
            self.canvas.create_oval(
                x0 + a - pad + ox, y0 + b - pad + oy,
                x0 + c + pad + ox, y0 + d + pad + oy,
                fill=fill, outline="", tags=tags,
            )

    def _draw_cloud_shading(self, x0, y0, w, h, band=True):
        """Subtle underside tone plus a top-left shine for a little volume."""
        (bx0, by0, bx1, by1), bumps, _ = self._cloud_bumps(w, h)
        tags = ("activity",)
        if band and bumps:
            # Soft shade low inside the body (not a line crossing the puffs).
            bw, bh = bx1 - bx0, by1 - by0
            self.canvas.create_oval(
                x0 + bx0 + bw * 0.24, y0 + by1 - 24,
                x0 + bx1 - bw * 0.24, y0 + by1 - 12,
                fill=CLOUD_SHADE, outline="", tags=tags,
            )
        if bumps:
            a, b, c, d = bumps[0]
            cx, cy, rr = (a + c) / 2.0, (b + d) / 2.0, (c - a) / 2.0
            sx, sy = cx - rr * 0.30, cy - rr * 0.42
            self.canvas.create_oval(
                x0 + sx - min(11.0, rr * 0.42), y0 + sy - 3.0,
                x0 + sx + min(11.0, rr * 0.42), y0 + sy + 3.0,
                fill=CLOUD_SHINE, outline="", tags=tags,
            )

    def _draw_activity(self):
        if not self.activity_kind:
            return
        t = self.phase
        layout = self._cloud_layout()
        cell = SPRITE_CELL
        body_top = self.window_h - (12 * cell + SPRITE_BOTTOM_MARGIN + FESTIVE_HEADROOM)
        tool_scene = self.activity_kind == "tool"
        if tool_scene:
            # The seated desk scene raises the mascot and the monitor above the
            # standing sprite, so the cloud sits higher to stay clear of it.
            body_top -= TYPING_SCENE_RAISE
        # Dynamic frame: ease toward the content size, but never render smaller
        # than the text needs, so nothing is clipped while the cloud settles.
        target_w, target_h = layout["target_w"], layout["target_h"]
        if self._cloud_w is None:
            self._cloud_w = target_w
        else:
            self._cloud_w += (target_w - self._cloud_w) * CLOUD_EASE
            if abs(target_w - self._cloud_w) < 0.6:
                self._cloud_w = target_w
        needed_w = layout["needed_w"]
        w = min(max(self._cloud_w, needed_w), max(needed_w, self.window_w - 8))
        # Height snaps to the layout target: the window geometry must stay put
        # between layout changes, otherwise the whole frame visibly shivers.
        h = float(target_h)
        self._cloud_w, self._cloud_h = w, h
        cloud_bottom = body_top - CLOUD_THOUGHT_H
        bob = 1.6 * math.sin(t * 3.0)
        y0 = cloud_bottom - h + bob
        cx = self._sprite_center_x()
        x0 = max(4.0, min(cx - w / 2.0, self.window_w - 4 - w))
        self._cloud_rect = (x0, y0, x0 + w, y0 + h)

        # Thought bubbles trailing from the head up to the cloud underside.
        cloud_cx = x0 + w / 2.0
        head_x = cx - 8.0 if tool_scene else cx + 5.0
        if tool_scene:
            # Facing right toward the monitor, so the trail stays on the left.
            trail_x = cx - 40.0
        else:
            trail_x = cx + max(-36.0, min(36.0, cloud_cx - cx))
        y_near = body_top - 3.0
        y_far = cloud_bottom + 5.0 + bob * 0.6
        for i, r in enumerate((7.0, 5.2, 3.2)):
            f = i / 2.0
            bx = head_x + (trail_x - head_x) * f
            by = y_near + (y_far - y_near) * f + math.sin(t * 3.2 + i * 1.1) * 1.2
            self.canvas.create_oval(
                bx - r, by - r, bx + r, by + r,
                fill=CLOUD_BG, outline=ORANGE_DARK, width=1, tags=("activity",),
            )

        # Cloud silhouette: shadow, outline, fill, then a little shading.
        self._draw_cloud_silhouette(x0, y0, w, h, "#0B0A09", pad=0, offset=(3, 4))
        self._draw_cloud_silhouette(x0, y0, w, h, ORANGE_DARK, pad=2)
        self._draw_cloud_silhouette(x0, y0, w, h, CLOUD_BG, pad=0)
        self._draw_cloud_shading(x0, y0, w, h, band=not tool_scene)

        dots = "." * (1 + int(t * 3.5) % 3)
        text_x = x0 + CLOUD_PAD_X
        if tool_scene:
            spinner = "|/-\\"[int(t * 9.0) % 4]
            header = f"{spinner} {layout['header']}{dots}"
        else:
            header = f"{layout['header']}{dots}"
        self.canvas.create_text(
            text_x, y0 + CLOUD_PAD_TOP - 3, text=header, anchor="nw", fill=CLOUD_INK,
            font=layout["header_font"], tags=("activity",),
        )

        bar_h = CLOUD_BAR_H if tool_scene else 0
        content_bottom = y0 + h - CLOUD_PAD_BOTTOM - bar_h
        lines = layout["lines"]
        count = len(lines)
        for idx, line in enumerate(lines):
            # Bottom-aligned: existing text stays put while the cloud grows up.
            row_y = content_bottom - (count - idx) * CLOUD_LINE_H
            shade = (idx + 1) / count if count else 1.0
            self.canvas.create_text(
                text_x, row_y, text=line, anchor="nw",
                fill=_mix_hex(CLOUD_FAINT, CLOUD_BODY, shade),
                font=layout["body_font"], tags=("activity",),
            )
        if not tool_scene and lines and int(t * 2.4) % 2 == 0:
            caret_x = text_x + layout["body_font"].measure(lines[-1]) + 3
            caret_y = content_bottom - CLOUD_LINE_H
            self.canvas.create_rectangle(
                caret_x, caret_y + 4, caret_x + 2, caret_y + 18,
                fill=ORANGE_DARK, outline="", tags=("activity",),
            )
        if tool_scene:
            # Progress bar shimmer.
            bar_x0, bar_x1 = text_x, x0 + w - CLOUD_PAD_X
            bar_y = y0 + h - CLOUD_PAD_BOTTOM - 8
            self.canvas.create_rectangle(
                bar_x0, bar_y, bar_x1, bar_y + 4,
                fill="#E2D6CA", outline="", tags=("activity",),
            )
            seg = (bar_x1 - bar_x0) * 0.22
            travel = (bar_x1 - bar_x0) + seg
            bx = bar_x0 - seg + (t * 90.0) % travel
            bx0 = max(bar_x0, bx)
            bx1 = min(bar_x1, bx + seg)
            if bx1 > bx0:
                self.canvas.create_rectangle(
                    bx0, bar_y, bx1, bar_y + 4, fill=ORANGE, outline="", tags=("activity",),
                )

    def _draw_bubble(self):
        if not self.caption and not self._recent_prompts:
            return
        visible, used, has_above, has_below, bw = self._bubble_metrics()
        if not visible:
            return
        pad_x = 12
        y0 = BUBBLE_TOP
        bh = used + 18
        W = self.window_w
        x0 = (W - bw) // 2
        c = self.canvas
        c.create_rectangle(x0 + 2, y0 + 2, x0 + bw + 2, y0 + bh + 2, fill="#0B0A09", outline="", tags=("bubble",))
        c.create_rectangle(x0, y0, x0 + bw, y0 + bh, fill=BUBBLE_BG, outline=ORANGE, width=2, tags=("bubble",))
        c.create_polygon(
            W // 2 - 7, y0 + bh, W // 2 + 7, y0 + bh, W // 2, y0 + bh + 9,
            fill=BUBBLE_BG, outline=ORANGE, width=2, tags=("bubble",),
        )
        c.create_rectangle(
            W // 2 - 5, y0 + bh - 1, W // 2 + 5, y0 + bh + 1,
            fill=BUBBLE_BG, outline="", tags=("bubble",),
        )
        y = y0 + 9
        inner_left = x0 + pad_x
        for row in visible:
            rh = row["height"]
            if row.get("rule"):
                c.create_line(x0 + 14, y + rh // 2, x0 + bw - 14, y + rh // 2, fill=ORANGE_DARK, width=1, tags=("bubble",))
                y += rh
                continue
            if row.get("code"):
                c.create_rectangle(x0 + 5, y, x0 + bw - 5, y + rh, fill=CODE_BG, outline="", tags=("bubble",))
            if row.get("center"):
                total_w = sum(font.measure(text) for text, font, color, bg, dy in row["segments"])
                x = x0 + max(pad_x, (bw - total_w) / 2)
            else:
                x = inner_left
            for text, font, color, bg, dy in row["segments"]:
                width = font.measure(text)
                linespace = font.metrics("linespace")
                if bg and not row.get("code"):
                    c.create_rectangle(x - 1, y + 1, x + width + 1, y + linespace + 1, fill=bg, outline="", tags=("bubble",))
                if text:
                    c.create_text(x, y + 2 + dy, text=text, font=font, fill=color, anchor="nw", tags=("bubble",))
                x += width
            y += rh
        if has_above:
            c.create_text(W - 16, y0 + 4, text="▲", fill=ORANGE_LIGHT, font=("Segoe UI", 8), anchor="n", tags=("bubble",))
        if has_below:
            c.create_text(W - 16, y0 + bh - 4, text="▼", fill=ORANGE_LIGHT, font=("Segoe UI", 8), anchor="s", tags=("bubble",))

    def _render(self):
        if self.activity_kind:
            self._cloud_layout()  # sizes the window before anything is drawn
        self._resize_window_to_content()
        if self._bubble_dirty:
            self.canvas.delete("bubble")
            self._draw_bubble()
            self._bubble_dirty = False
        self.canvas.delete("activity")
        self._draw_activity()
        self.canvas.delete("sprite")
        self._draw_sprite(self._sprite_center_x(), self._sprite_center_y())

    def _tick(self):
        if self.closed:
            return
        self._drain()
        if self.closed:
            return
        self._poll_voice_control()
        if self.closed:
            return
        self._refresh_active()
        self.listener.poll()
        esc_down = self.listener.keys.escape_down()
        if esc_down and not self._esc_prev and (self.coordinator is None or self.is_active):
            self._escape_edge()
        self._esc_prev = esc_down
        self._check_winh()
        if self.caption and time.monotonic() > self.caption_until:
            self.caption = ""
            self._md_layout_dirty = True
            self._bubble_dirty = True
            self.caption_scroll = 0
        if self.state != "listening" and self.caption.startswith("Listening"):
            self.caption = ""
            self._md_layout_dirty = True
            self._bubble_dirty = True
        self.phase = (self.phase + 0.045) % 1000
        self._render()
        if not self.closed:
            self.root.after(45, self._tick)

    def shutdown(self, fast: bool = False):
        if self.closed:
            return
        self.closed = True
        if self.coordinator is not None:
            try:
                self.coordinator.unregister()
            except Exception as exc:
                log_line(f"unregister-error {type(exc).__name__}: {exc}")
        try:
            self._stop_stt()
            if self.input_window is not None:
                try:
                    self.input_window.destroy()
                except Exception:
                    pass
                self.input_window = None
            self._stop_wake_listener()
            self.speaker.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        if self.on_quit:
            try:
                try:
                    self.on_quit(fast=fast)
                except TypeError:
                    self.on_quit()
            except Exception as exc:
                log_line(f"quit-error {type(exc).__name__}: {exc}")


def main():
    parser = argparse.ArgumentParser(description="Pi desktop mascot")
    parser.add_argument("--no-voice", action="store_true", help="show the mascot without opening the microphone")
    args = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("Pi desktop mascot currently targets Windows")
    try:
        root = tk.Tk()
        mascot = Mascot(root, use_voice=not args.no_voice)
        root.mainloop()
    except Exception as exc:
        log_line(f"fatal {type(exc).__name__}: {exc}")
        raise


if __name__ == "__main__":
    main()
