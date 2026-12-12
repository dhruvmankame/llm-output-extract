"""A forgiving JSON reader for text produced by LLMs.

Strict JSON is tried with the standard library first. Only when that fails does
the lenient reader run, and it records every deviation it accepted as a repair,
so callers can tell exact JSON apart from repaired JSON.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

MAX_DEPTH = 200


class ParseError(ValueError):
    def __init__(self, message: str, pos: int):
        super().__init__(f"{message} at offset {pos}")
        self.message = message
        self.pos = pos


@dataclass
class Parsed:
    value: Any
    start: int
    end: int  # exclusive
    repairs: List[str] = field(default_factory=list)


_OPEN_QUOTES = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "`": "`"}
_ESCAPES = {'"': '"', "'": "'", "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_LITERALS = {
    "true": (True, None), "false": (False, None), "null": (None, None),
    "True": (True, "python-literal"), "False": (False, "python-literal"), "None": (None, "python-literal"),
    "undefined": (None, "undefined-as-null"), "NaN": (None, "nan-as-null"), "Infinity": (None, "infinity-as-null"),
}
_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$")
_IDENT = _IDENT_START | set("0123456789-.")
_STRUCT = set(",}]\n")


def _const_fail(c: str) -> Any:
    raise ValueError(c)


class _Reader:
    def __init__(self, s: str, pos: int = 0):
        self.s = s
        self.i = pos
        self.repairs: List[str] = []

    def repair(self, name: str) -> None:
        if name not in self.repairs:
            self.repairs.append(name)

    def peek(self, off: int = 0) -> str:
        j = self.i + off
        return self.s[j] if j < len(self.s) else ""

    def skip_ws(self) -> None:
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t\r\n\ufeff\u00a0":
                if c == "\ufeff":
                    self.repair("bom")
                self.i += 1
            elif s.startswith("//", self.i):
                self.repair("comments")
                nl = s.find("\n", self.i)
                self.i = len(s) if nl < 0 else nl + 1
            elif s.startswith("/*", self.i):
                self.repair("comments")
                end = s.find("*/", self.i + 2)
                if end < 0:
                    raise ParseError("unterminated comment", self.i)
                self.i = end + 2
            else:
                return

    def read_string(self) -> str:
        s = self.s
        q = s[self.i]
        close = _OPEN_QUOTES[q]
        if q != '"':
            self.repair("smart-quotes" if q in "\u201c\u2018" else "single-quotes")
        self.i += 1
        out: List[str] = []
        while True:
            if self.i >= len(s):
                raise ParseError("unterminated string", self.i)
            c = s[self.i]
            if c == close or (q in '"\u201c' and c == "\u201d") or (q in "'\u2018" and c == "\u2019"):
                self.i += 1
                return "".join(out)
            if c == "\\":
                n = self.peek(1)
                if n in _ESCAPES:
                    out.append(_ESCAPES[n])
                    self.i += 2
                elif n == "u":
                    hexs = s[self.i + 2:self.i + 6]
                    if len(hexs) == 4 and all(h in "0123456789abcdefABCDEF" for h in hexs):
                        out.append(chr(int(hexs, 16)))
                        self.i += 6
                    else:
                        self.repair("invalid-escape")
                        out.append("u")
                        self.i += 2
                elif n == "":
                    raise ParseError("unterminated string", self.i)
                else:
                    if n not in " \t":
                        self.repair("invalid-escape")
                    out.append(n)
                    self.i += 2
                continue
            if c == "\n":
                # A raw newline ends the line; if the next thing looks like the end of
                # this string's container, treat the newline as (illegal) whitespace.
                rest = s[self.i + 1:].lstrip()
                if rest[:1] in (",", "}", "]", ":") or rest == "":
                    self.i += 1
                    continue
                self.repair("newline-in-string")
            out.append(c)
            self.i += 1

    def read_number(self) -> Any:
        s = self.s
        j = self.i
        if s[j] in "+-" and j + 1 < len(s) and (s[j + 1].isdigit() or s[j + 1] == "."):
            j += 1
        before = 0
        while j < len(s) and s[j].isdigit():
            j += 1
            before += 1
        after = 0
        if j < len(s) and s[j] == ".":
            j += 1
            while j < len(s) and s[j].isdigit():
                j += 1
                after += 1
            if before == 0 and after == 0:
                raise ParseError("invalid number", self.i)
            had_dot = True
        else:
            had_dot = False
        if before == 0 and after == 0:
            raise ParseError("invalid number", self.i)
        is_float = had_dot
        if j < len(s) and s[j] in "eE":
            k = j + 1
            if k < len(s) and s[k] in "+-":
                k += 1
            if k < len(s) and s[k].isdigit():
                is_float = True
                j = k
                while j < len(s) and s[j].isdigit():
                    j += 1
        tok = s[self.i:j]
        start = self.i
        self.i = j
        if tok.startswith("+"):
            self.repair("leading-plus")
            tok = tok[1:]
        neg = tok.startswith("-")
        body = tok[1:] if neg else tok
        sign = "-" if neg else ""
        if body.startswith("."):
            self.repair("number-format")
            body = "0" + body
        if had_dot and body.endswith(".") and not body.endswith(".."):
            # trailing dot, possibly before exponent
            self.repair("number-format")
            body = body[:-1]
        if "e" in body.lower():
            mant, _, exp = body.lower().partition("e")
            if mant.endswith("."):
                self.repair("number-format")
                mant = mant[:-1]
            body = mant + "e" + exp
        intpart = body.split(".")[0].split("e")[0]
        if len(intpart) > 1 and intpart.startswith("0"):
            self.repair("number-format")
            stripped = intpart.lstrip("0") or "0"
            body = stripped + body[len(intpart):]
        tok = sign + body
        try:
            return float(tok) if is_float else int(tok)
        except ValueError:
            raise ParseError("invalid number", start)

    def read_word(self, allow_bare_string: bool) -> Any:
        s = self.s
        if s.startswith("-Infinity", self.i):
            self.repair("infinity-as-null")
            self.i += 9
            return None
        j = self.i
        while j < len(s) and s[j] in _IDENT:
            j += 1
        word = s[self.i:j]
        if word in _LITERALS and (j >= len(s) or s[j] not in _IDENT_START):
            val, rep = _LITERALS[word]
            if rep:
                self.repair(rep)
            self.i = j
            return val
        if not allow_bare_string or self.i >= len(s) or s[self.i] in ",}]:":
            raise ParseError(f"unexpected {word[:20]!r}" if word else f"unexpected {s[self.i]!r}", self.i)
        k = self.i
        while k < len(s) and s[k] not in _STRUCT:
            k += 1
        val_s = s[self.i:k].strip()
        self.repair("unquoted-value")
        self.i = k
        return val_s

    def parse_value(self, depth: int = 0) -> Any:
        if depth > MAX_DEPTH:
            raise ParseError("nesting too deep", self.i)
        self.skip_ws()
        if self.i >= len(self.s):
            raise ParseError("unexpected end of input", self.i)
        c = self.s[self.i]
        if c == "{":
            return self.parse_object(depth)
        if c == "[":
            return self.parse_array(depth)
        if c in _OPEN_QUOTES:
            return self.read_string()
        if c.isdigit() or (c in "-+." and self.peek(1) != "" and (self.peek(1).isdigit() or self.peek(1) == "." or self.s.startswith("-Infinity", self.i))):
            if c == "-" and self.s.startswith("-Infinity", self.i):
                self.repair("infinity-as-null")
                self.i += 9
                return None
            return self.read_number()
        return self.read_word(allow_bare_string=True)

    def _read_key(self) -> str:
        self.skip_ws()
        c = self.peek()
        if c in _OPEN_QUOTES:
            return self.read_string()
        s = self.s
        j = self.i
        while j < len(s) and s[j] not in ":= \t\r\n,}]" and s[j] not in _OPEN_QUOTES:
            j += 1
        if j == self.i:
            raise ParseError(f"expected object key, got {c!r}", self.i)
        self.repair("unquoted-keys")
        key = s[self.i:j]
        self.i = j
        return key

    def parse_object(self, depth: int) -> dict:
        self.i += 1
        obj: dict = {}
        while True:
            self.skip_ws()
            c = self.peek()
            if c == "}":
                self.i += 1
                return obj
            if c == "":
                raise ParseError("unterminated object", self.i)
            if c == ",":
                self.i += 1
                self.skip_ws()
                if self.peek() == "}":
                    self.repair("trailing-comma")
                elif self.peek() == ",":
                    self.repair("extra-comma")
                continue
            key = self._read_key()
            self.skip_ws()
            if self.peek() == ":":
                self.i += 1
            elif self.peek() == "=":
                self.repair("equals-separator")
                self.i += 1
            else:
                raise ParseError("expected ':' after object key", self.i)
            self.skip_ws()
            if self.peek() in (",", "}", ""):
                raise ParseError("missing value after ':'", self.i)
            if key in obj:
                self.repair("duplicate-keys")
            obj[key] = self.parse_value(depth + 1)
            self.skip_ws()
            c = self.peek()
            if c in (",", "}", ""):
                continue
            if c in _OPEN_QUOTES or c in "{[" or c in _IDENT_START:
                self.repair("missing-comma")
                continue
            raise ParseError(f"expected ',' or '}}', got {c!r}", self.i)

    def parse_array(self, depth: int) -> list:
        self.i += 1
        arr: list = []
        while True:
            self.skip_ws()
            c = self.peek()
            if c == "]":
                self.i += 1
                return arr
            if c == "":
                raise ParseError("unterminated array", self.i)
            if c == ",":
                self.i += 1
                self.skip_ws()
                if self.peek() == "]":
                    self.repair("trailing-comma")
                elif self.peek() == ",":
                    self.repair("extra-comma")
                continue
            arr.append(self.parse_value(depth + 1))
            self.skip_ws()
            c = self.peek()
            if c in (",", "]", ""):
                continue
            if c in _OPEN_QUOTES or c in "{[" or c.isdigit() or c in "-":
                self.repair("missing-comma")
                continue
            raise ParseError(f"expected ',' or ']', got {c!r}", self.i)


def parse_at(s: str, pos: int, lenient: bool = True) -> Optional[Parsed]:
    """Parse one JSON value starting at ``pos``. Returns None if nothing parses."""
    repairs: List[str] = []

    def collect_pairs(pairs: List[Tuple[str, Any]]) -> dict:
        obj: dict = {}
        for key, value in pairs:
            if key in obj and "duplicate-keys" not in repairs:
                repairs.append("duplicate-keys")
            obj[key] = value
        return obj

    try:
        value, end = json.JSONDecoder(parse_constant=_const_fail, object_pairs_hook=collect_pairs).raw_decode(s, pos)
        return Parsed(value, pos, end, repairs)
    except (ValueError, RecursionError):
        if not lenient:
            return None
    r = _Reader(s, pos)
    try:
        value = r.parse_value()
    except (ParseError, RecursionError, IndexError):
        return _complete_truncated(s, pos)
    return Parsed(value, pos, r.i, list(r.repairs))


def _complete_truncated(s: str, pos: int) -> Optional[Parsed]:
    """Close a JSON object/array that was cut off at the end of the text (e.g. max_tokens)."""
    BS = chr(92)
    stack: List[str] = []
    quote: Optional[str] = None
    escaped = False
    i = pos
    while i < len(s):
        c = s[i]
        if quote:
            if escaped:
                escaped = False
            elif c == BS:
                escaped = True
            elif c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "{[":
            stack.append("}" if c == "{" else "]")
        elif c in "}]":
            if not stack or stack[-1] != c:
                return None
            stack.pop()
            if not stack:
                return None  # balanced but invalid for another reason
        i += 1
    if not stack:
        return None
    frag = s[pos:]
    if escaped:
        frag = frag[:-1]
    if quote:
        # cut inside a string
        k = frag.rfind(quote)
        before = frag[:k].rstrip()
        if stack[-1] == "}" and before[-1:] in ("{", ","):
            # an unfinished key: drop it
            frag = before[:-1] if before.endswith(",") else before
        elif stack[-1] == "}" and before.endswith(":"):
            frag = frag + quote  # unfinished string value: keep what arrived
        elif stack[-1] == "]":
            frag = frag + quote  # unfinished string item: keep it
        else:
            return None  # e.g. {"id" cut in the middle of a key
    elif stack[-1] == "}" and frag.rstrip()[-1:] not in (",", "{", "}", "]") and ":" in frag:
        # cut right after a key with no colon yet? handled below; cut inside a bare value is kept
        pass
    tail = frag.rstrip()
    # a complete key with no colon yet, e.g. {"a": 1, "bc
    if not quote and stack[-1] == "}" and tail[-1:] in ("\"", "'"):
        q = tail[-1]
        k = tail.rfind(q, 0, len(tail) - 1)
        if k >= 0 and tail[:k].rstrip()[-1:] in ("{", ","):
            tail = tail[:k].rstrip()
            if tail.endswith(","):
                tail = tail[:-1].rstrip()
    changed = True
    while changed and tail:
        changed = False
        if tail[-1] == ",":
            tail = tail[:-1].rstrip()
            changed = True
        elif tail[-1] == ":":
            # dangling key: drop the key too
            tail = tail[:-1].rstrip()
            if tail[-1:] in ("\"", "'"):
                q = tail[-1]
                k = tail.rfind(q, 0, len(tail) - 1)
                tail = tail[:k].rstrip() if k >= 0 else tail
                if tail.endswith(","):
                    tail = tail[:-1].rstrip()
            changed = True
    # a bare literal cut off at the end, e.g. "ok": fa  ->  false
    m = re.search(r":\s*([A-Za-z]+)$", tail) if stack[-1] == "}" else re.search(r"(?:^\[|,)\s*([A-Za-z]+)$", tail)
    if m and not quote:
        word = m.group(1)
        full = [w for w in ("true", "false", "null", "True", "False", "None") if w.startswith(word) and w != word]
        if full:
            tail = tail[: m.start(1)] + full[0]
        elif word not in _LITERALS:
            # an unfinished bare word is more likely a cut-off value than real data; drop it
            head = tail[: m.start(1)].rstrip()
            if head.endswith(":"):
                head = head[:-1].rstrip()
                km = re.search(r'("[^"]*"|\'[^\']*\'|[A-Za-z_][\w.\-]*)$', head)
                if km:
                    head = head[: km.start()].rstrip()
            if head.endswith(","):
                head = head[:-1].rstrip()
            tail = head
    completed = tail + "".join(reversed(stack))
    r = _Reader(completed, 0)
    try:
        value = r.parse_value()
    except (ParseError, RecursionError, IndexError):
        return None
    if completed[r.i:].strip():
        return None
    return Parsed(value, pos, len(s), list(r.repairs) + ["truncated"])


def loads_lenient(s: str) -> Tuple[Any, List[str]]:
    """Parse a whole string as lenient JSON. Raises ValueError on failure."""
    text = s
    stripped = text.lstrip()
    offset = len(text) - len(stripped)
    p = parse_at(stripped, 0)
    if p is None:
        raise ValueError("not valid JSON, even with repairs")
    if "unquoted-value" in p.repairs and not isinstance(p.value, (dict, list)):
        raise ValueError("not valid JSON, even with repairs")
    tail = stripped[p.end:].strip()
    if tail and "truncated" not in p.repairs:
        raise ValueError(f"unexpected trailing text {tail[:30]!r}")
    return p.value, p.repairs
