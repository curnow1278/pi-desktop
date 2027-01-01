"""Tiny LaTeX -> text renderer for the mascot bubble.

One small parser feeds two renderers:

* ``latex_to_unicode(expr)`` -> flat string (Unicode super/subscripts). Used for
  plain-text fallbacks and for scripts nested inside a script.
* ``latex_to_pieces(expr)``  -> ``[(text, level)]`` where ``level`` is ``0`` for
  base text, ``1`` for superscript and ``-1`` for subscript. The bubble draws the
  script pieces with a smaller raised/lowered font, so ``e^{-x^2/(4\alpha t)}``
  looks like real math instead of ``e^(-x²/(4α t))``.
"""

from __future__ import annotations

import re
import unicodedata

_SYMBOLS = {
    # greek
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "varkappa": "ϰ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "varpi": "ϖ",
    "rho": "ρ", "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "digamma": "ϝ",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # binary operators / relations
    "times": "×", "cdot": "·", "ast": "∗", "star": "⋆", "bullet": "•", "div": "÷",
    "pm": "±", "mp": "∓", "oplus": "⊕", "ominus": "⊖", "otimes": "⊗", "circ": "∘",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "approx": "≈", "equiv": "≡", "cong": "≅", "simeq": "≃", "doteq": "≐", "asymp": "≍",
    "sim": "∼", "propto": "∝", "ll": "≪", "gg": "≫", "prec": "≺", "succ": "≻",
    "preceq": "⪯", "succeq": "⪰", "perp": "⊥", "parallel": "∥", "mid": "∣", "nmid": "∤",
    "wedge": "∧", "vee": "∨", "neg": "¬", "lnot": "¬", "setminus": "∖",
    "top": "⊤", "bot": "⊥", "vdash": "⊢", "models": "⊨",
    # sets / logic / arrows
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃", "nexists": "∄",
    "emptyset": "∅", "varnothing": "∅",
    "to": "→", "rightarrow": "→", "rarr": "→", "leftarrow": "←", "larr": "←",
    "leftrightarrow": "↔", "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "iff": "⟺", "implies": "⟹", "impliedby": "⟸",
    "mapsto": "↦", "longmapsto": "⟼",
    "uparrow": "↑", "downarrow": "↓", "updownarrow": "↕",
    # big operators / misc symbols
    "infty": "∞", "partial": "∂", "nabla": "∇", "sum": "∑", "prod": "∏", "coprod": "∐",
    "int": "∫", "iint": "∬", "oint": "∮", "aleph": "ℵ", "wp": "℘", "surd": "√",
    "hbar": "ℏ", "ell": "ℓ", "imath": "ı", "jmath": "ȷ", "Re": "ℜ", "Im": "ℑ",
    "dots": "…", "ldots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
    "degree": "°", "angle": "∠", "triangle": "△", "square": "□", "checkmark": "✓",
    "prime": "′", "dagger": "†", "ddagger": "‡",
    "flat": "♭", "sharp": "♯", "natural": "♮",
    # delimiters
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋",
    "lceil": "⌈", "rceil": "⌉", "lbrace": "{", "rbrace": "}",
    "lbrack": "[", "rbrack": "]", "vert": "|", "Vert": "‖", "backslash": "\\",
    # named operators
    "sin": "sin", "cos": "cos", "tan": "tan", "cot": "cot", "sec": "sec", "csc": "csc",
    "arcsin": "arcsin", "arccos": "arccos", "arctan": "arctan",
    "sinh": "sinh", "cosh": "cosh", "tanh": "tanh",
    "log": "log", "ln": "ln", "lg": "lg", "exp": "exp", "lim": "lim", "limsup": "lim sup",
    "liminf": "lim inf", "max": "max", "min": "min", "sup": "sup", "inf": "inf",
    "det": "det", "dim": "dim", "ker": "ker", "deg": "deg", "gcd": "gcd", "arg": "arg",
    "Pr": "Pr", "hom": "hom", "tr": "tr", "rank": "rank",
}

_ACCENTS = {
    "hat": "\u0302", "widehat": "\u0302", "bar": "\u0304", "overline": "\u0304",
    "vec": "\u20d7", "tilde": "\u0303", "widetilde": "\u0303",
    "dot": "\u0307", "ddot": "\u0308", "check": "\u030c", "breve": "\u0306",
    "acute": "\u0301", "grave": "\u0300", "underline": "\u0332",
}

_FONT_CMDS = {
    "text", "textrm", "textbf", "textit", "textnormal",
    "mathrm", "mathbf", "mathit", "mathcal", "mathfrak", "mathsf", "mathtt",
    "operatorname", "operatorname*",
}

# sizing / spacing commands that carry no visible content
_SIZE_CMDS = {
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
    "biggl", "biggr", "Biggl", "Biggr", "middle",
    "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle",
    "limits", "nolimits", "strut", "mathstrut", "phantom", "hphantom", "vphantom",
}

_SPACE_CMDS = {
    "quad": " ", "qquad": "  ", "thinspace": "", "medspace": " ", "thickspace": " ",
    "enspace": " ", "hspace": " ", "kern": "",
}

_ESCAPED = {
    "{": "{", "}": "}", "%": "%", "$": "$", "#": "#", "&": "&", "_": "_",
    "|": "‖", " ": " ", "-": "-",
}

_BLACKBOARD = {
    "R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ", "P": "ℙ", "E": "𝔼", "F": "𝔽", "H": "ℍ",
}

_SUP_MAP = str.maketrans("0123456789+-=()inabk", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁱⁿᵃᵇᵏ")
_SUB_MAP = str.maketrans("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")


def _script_text(content: str, mapping, marker: str) -> str:
    """Unicode script characters when every glyph has one, else ``^(...)``."""
    mapped = content.translate(mapping)
    if all(ch not in content or mapped[idx] != content[idx] for idx, ch in enumerate(content)):
        return mapped
    return f"{marker}({content})"


class _Parser:
    """Minimal recursive-descent reader for the LaTeX subset we care about."""

    def __init__(self, src: str) -> None:
        self.src = src
        self.i = 0

    def parse(self):
        nodes, _ = self._seq(None)
        return _merge_nodes(nodes)

    # -- scanning ---------------------------------------------------------
    def _seq(self, stop):
        nodes = []
        buf = []

        def flush():
            if buf:
                nodes.append(("txt", "".join(buf)))
                buf.clear()

        while self.i < len(self.src):
            ch = self.src[self.i]
            if stop and ch == stop:
                break
            if ch == "\\":
                self.i += 1
                node = self._command()
                if node is None:
                    continue
                flush()
                nodes.append(node)
                continue
            if ch in "^_":
                self.i += 1
                arg = self._group_or_token()
                flush()
                nodes.append(("sup" if ch == "^" else "sub", arg))
                continue
            if ch == "{":
                self.i += 1
                inner, _ = self._seq("}")
                if self.i < len(self.src) and self.src[self.i] == "}":
                    self.i += 1
                flush()
                nodes.append(("grp", _merge_nodes(inner)))
                continue
            if ch == "}":  # unbalanced brace: keep it visible
                self.i += 1
                buf.append(ch)
                continue
            self.i += 1
            buf.append(" " if ch in "&~" else ch)
        flush()
        return nodes, self.i

    def _group_or_token(self):
        self._skip_space()
        if self.i >= len(self.src):
            return []
        ch = self.src[self.i]
        if ch == "{":
            self.i += 1
            inner, _ = self._seq("}")
            if self.i < len(self.src) and self.src[self.i] == "}":
                self.i += 1
            return [("grp", _merge_nodes(inner))]
        if ch == "\\":
            self.i += 1
            node = self._command()
            return [node] if node is not None else []
        self.i += 1
        return [("txt", ch)]

    def _skip_space(self):
        while self.i < len(self.src) and self.src[self.i] in " \t":
            self.i += 1

    def _command(self):
        if self.i >= len(self.src):
            return None
        ch = self.src[self.i]
        if not ch.isalpha():
            self.i += 1
            if ch == "\\":  # row separator
                if self.i < len(self.src) and self.src[self.i] == "[":
                    end = self.src.find("]", self.i)
                    self.i = len(self.src) if end < 0 else end + 1
                return ("txt", " ; ")
            if ch in _ESCAPED:
                return ("txt", _ESCAPED[ch])
            if ch in ",;:!":
                return ("txt", "" if ch in ",!" else " ")
            return ("txt", ch)
        start = self.i
        while self.i < len(self.src) and self.src[self.i].isalpha():
            self.i += 1
        name = self.src[start:self.i]
        if name in _SIZE_CMDS:
            return None
        if name in _SPACE_CMDS:
            return ("txt", _SPACE_CMDS[name])
        if name in ("frac", "dfrac", "tfrac", "binom"):
            num = self._group_or_token()
            den = self._group_or_token()
            if name == "binom":
                return ("binom", num, den)
            return ("frac", num, den)
        if name == "sqrt":
            index = None
            if self.i < len(self.src) and self.src[self.i] == "[":
                self.i += 1
                index, _ = self._seq("]")
                if self.i < len(self.src) and self.src[self.i] == "]":
                    self.i += 1
                index = _merge_nodes(index)
            return ("sqrt", index, self._group_or_token())
        if name in _ACCENTS:
            return ("acc", _ACCENTS[name], self._group_or_token())
        if name in _FONT_CMDS:
            return ("grp", self._group_or_token())
        if name == "mathbb":
            arg = _flat(self._group_or_token())
            return ("txt", "".join(_BLACKBOARD.get(c, c) for c in arg))
        if name in ("begin", "end"):
            self._group_or_token()
            return None
        if name in _SYMBOLS:
            return ("txt", _SYMBOLS[name])
        return ("txt", name)  # unknown command: show the bare name


def _merge_nodes(nodes):
    """Join neighbouring text nodes so atom detection stays meaningful."""
    out = []
    for node in nodes:
        if node[0] == "txt" and out and out[-1][0] == "txt":
            out[-1] = ("txt", out[-1][1] + node[1])
        else:
            out.append(node)
    return out


def _flat(nodes) -> str:
    parts = []
    for node in nodes:
        kind = node[0]
        if kind == "txt":
            parts.append(node[1])
        elif kind == "grp":
            parts.append(_flat(node[1]))
        elif kind == "sup":
            parts.append(_script_text(_flat(node[1]), _SUP_MAP, "^"))
        elif kind == "sub":
            parts.append(_script_text(_flat(node[1]), _SUB_MAP, "_"))
        elif kind == "frac":
            num, den = _flat(node[1]), _flat(node[2])
            if _needs_parens(node[1]):
                num = f"({num})"
            if _needs_parens(node[2]):
                den = f"({den})"
            parts.append(f"{num}/{den}")
        elif kind == "sqrt":
            idx = _flat(node[1]) if node[1] else ""
            parts.append(f"{idx}√({_flat(node[2])})")
        elif kind == "binom":
            parts.append(f"C({_flat(node[1])}, {_flat(node[2])})")
        elif kind == "acc":
            parts.append(_accent(_flat(node[2]), node[1]))
    return "".join(parts)


def _pieces(nodes, level=0):
    out = []
    for node in nodes:
        kind = node[0]
        if kind == "txt":
            out.append((node[1], level))
        elif kind == "grp":
            out.extend(_pieces(node[1], level))
        elif kind == "sup":
            out.append((_flat(node[1]), 1))
        elif kind == "sub":
            out.append((_flat(node[1]), -1))
        elif kind == "frac":
            num, den = node[1], node[2]
            wrap_num, wrap_den = _needs_parens(num), _needs_parens(den)
            if wrap_num:
                out.append(("(", level))
            out.extend(_pieces(num, level))
            if wrap_num:
                out.append((")", level))
            out.append(("/", level))
            if wrap_den:
                out.append(("(", level))
            out.extend(_pieces(den, level))
            if wrap_den:
                out.append((")", level))
        elif kind == "sqrt":
            if node[1]:
                out.extend(_pieces(node[1], level))
            out.append(("√(", level))
            out.extend(_pieces(node[2], level))
            out.append((")", level))
        elif kind == "binom":
            out.append(("C(", level))
            out.extend(_pieces(node[1], level))
            out.append((", ", level))
            out.extend(_pieces(node[2], level))
            out.append((")", level))
        elif kind == "acc":
            out.append((_accent(_flat(node[2]), node[1]), level))
    return out


def _merge_pieces(pieces):
    out = []
    for text, level in pieces:
        text = re.sub(r"\s+", " ", text)
        if not text:
            continue
        if out and out[-1][1] == level:
            out[-1] = (out[-1][0] + text, level)
        else:
            out.append((text, level))
    while out and not out[0][0].strip():
        out.pop(0)
    while out and not out[-1][0].strip():
        out.pop()
    for idx, (text, level) in enumerate(out):
        if idx == 0:
            out[idx] = (text.lstrip(), level)
        if idx == len(out) - 1:
            out[idx] = (out[idx][0].rstrip(), level)
    return [(text, level) for text, level in out if text]


def _accent(base: str, mark: str) -> str:
    base = base.strip()
    if not base:
        return ""
    return unicodedata.normalize("NFC", base[0] + mark) + base[1:]


def _balanced(text: str) -> bool:
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for ch in text:
        if ch in pairs:
            stack.append(ch)
        elif ch in ")]}":
            if not stack or pairs[stack.pop()] != ch:
                return False
    return not stack


def _is_single_atom(nodes) -> bool:
    bases = 0
    for node in nodes:
        kind = node[0]
        if kind in ("sup", "sub"):
            continue
        bases += 1
        if bases > 1:
            return False
        if kind == "txt":
            if len(node[1].strip()) > 1:
                return False
        elif kind == "grp":
            if not _is_single_atom(node[1]):
                return False
        elif kind in ("frac", "binom"):
            return False
    return bases <= 1


def _needs_parens(nodes) -> bool:
    flat = _flat(nodes).strip()
    if len(flat) <= 1:
        return False
    if flat[0] in "([{" and flat[-1] in ")]}" and _balanced(flat):
        return False
    if flat.startswith("√(") and flat.endswith(")") and _balanced(flat):
        return False
    if any(node[0] in ("frac", "binom") for node in nodes):
        return True
    return not _is_single_atom(nodes)


def latex_to_unicode(expr: str) -> str:
    """LaTeX -> single-line readable Unicode text."""
    return re.sub(r"\s+", " ", _flat(_Parser(expr or "").parse())).strip()


def latex_to_pieces(expr: str):
    """LaTeX -> ``[(text, level)]`` with level 0 base, 1 superscript, -1 subscript."""
    return _merge_pieces(_pieces(_Parser(expr or "").parse()))
