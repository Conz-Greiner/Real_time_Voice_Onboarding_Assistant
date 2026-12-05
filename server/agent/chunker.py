"""Streaming text -> speakable sentence chunks.

The LLM streams tokens; TTS needs complete sentences. This chunker sits in
between and emits a sentence as soon as a robust boundary is detected, so the
first audio chunk is on the wire while the LLM is still generating.

Boundary rules (each one exists because an LLM actually produces it):

* split after ``. ! ?`` and newline (also when followed by a closing quote);
* do NOT split inside decimals (``5.4``) or after known abbreviations
  (``Mr.``, ``U.S.`` ...);
* force-split buffers that grow past ``max_buffer`` chars at the last comma,
  else at the last space, so a runaway generation can never block TTS;
* ``flush()`` drains the remainder at end of turn.

Everything is pure Python with zero dependencies - it is unit tested.
"""
from __future__ import annotations

import re

_TERMINALS = ".!?\n"
_CLOSERS = "\"')]"
_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "st", "jr", "sr", "prof", "vs", "etc",
    "no", "u.s", "u.k", "inc", "ltd", "co", "approx",
}

MAX_BUFFER_CHARS = 240
MIN_SENTENCE_CHARS = 2
SOFT_SPLIT_MIN_CHARS = 90

_MARKDOWN_RE = re.compile(r"[*_`#~>\[\]|]+")
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2190-\u21FF\u2B00-\u2BFF]"
)
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_WORD_RE = re.compile(r"(\S+)\.$")


def sanitize_for_tts(text: str) -> str:
    """Strip markdown symbols, emoji and extra whitespace from LLM output."""
    text = _MARKDOWN_RE.sub("", text)
    text = _EMOJI_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def _ends_with_abbreviation(buf: str) -> bool:
    """True when the trailing period belongs to e.g. ``Mr.``"""
    m = _TRAILING_WORD_RE.search(buf)
    if not m:
        return False
    return m.group(1).lower() in _ABBREVIATIONS


class SentenceChunker:
    """Accumulates streaming fragments and yields complete sentences."""

    def __init__(self, max_buffer: int = MAX_BUFFER_CHARS) -> None:
        self._buf = ""
        self._max = max(40, max_buffer)

    def feed(self, fragment: str) -> list[str]:
        """Append a token fragment; returns zero or more complete sentences."""
        if not fragment:
            return []
        self._buf += fragment.replace("\r", "")
        return self._drain(final=False)

    def flush(self) -> str:
        """Drain whatever is left (end of turn)."""
        out = self._drain(final=True)
        rest = sanitize_for_tts(self._buf)
        self._buf = ""
        if rest:
            out.append(rest)
        return out

    # ------------------------------------------------------------------ impl

    def _drain(self, final: bool) -> list[str]:
        out: list[str] = []
        while True:
            idx = self._boundary(self._buf)
            if idx == -1:
                break
            sentence = self._buf[: idx + 1]
            self._buf = self._buf[idx + 1 :]
            sentence = sanitize_for_tts(sentence)
            if len(sentence) >= MIN_SENTENCE_CHARS:
                out.append(sentence)

        # Guard against pathological no-punctuation generations.
        while len(self._buf) > self._max:
            cut = self._buf.rfind(",", 0, self._max)
            if cut < SOFT_SPLIT_MIN_CHARS:
                cut = self._buf.rfind(" ", 0, self._max)
            if cut < SOFT_SPLIT_MIN_CHARS:
                cut = self._max
            piece, self._buf = self._buf[: cut + 1], self._buf[cut + 1 :]
            piece = sanitize_for_tts(piece)
            if piece:
                out.append(piece)

        if final:
            rest = sanitize_for_tts(self._buf)
            self._buf = ""
            if len(rest) >= MIN_SENTENCE_CHARS:
                out.append(rest)
        return out

    def _boundary(self, buf: str) -> int:
        """Index of the first robust sentence boundary in ``buf``, or -1."""
        n = len(buf)
        for i, ch in enumerate(buf):
            if ch not in _TERMINALS:
                continue
            if ch == ".":
                prev = buf[i - 1] if i > 0 else ""
                if prev.isdigit():
                    continue  # decimal number like 5.4
                if _ends_with_abbreviation(buf[: i + 1]):
                    continue
            else:
                # A newline is itself the separator: "line one\nLine two"
                # must split even though "L" follows directly.
                return i
            j = i
            while j + 1 < n and buf[j + 1] in _CLOSERS:
                j += 1
            nxt = buf[j + 1] if j + 1 < n else " "
            if j == n - 1 or nxt in " \n\t\"'":
                return j
        return -1
