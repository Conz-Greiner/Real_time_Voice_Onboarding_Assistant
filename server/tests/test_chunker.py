"""SentenceChunker: streaming text -> speakable sentences."""
from __future__ import annotations

from agent.chunker import SentenceChunker, sanitize_for_tts


def feed_text(text: str) -> list[str]:
    c = SentenceChunker()
    out: list[str] = []
    for ch in text:
        out.extend(c.feed(ch))
    out.extend(c.flush())
    return [s for s in out if s]


def test_split_on_period():
    c = SentenceChunker()
    out = c.feed("Hello there. How are you?")
    out += c.flush()
    assert out == ["Hello there.", "How are you?"]


def test_split_on_question_and_exclamation():
    c = SentenceChunker()
    out = c.feed("Really? Yes! Okay.")
    out += c.flush()
    assert out == ["Really?", "Yes!", "Okay."]


def test_no_split_inside_decimal():
    c = SentenceChunker()
    out = c.feed("It costs 5.40 dollars.")
    out += c.flush()
    assert out == ["It costs 5.40 dollars."]


def test_no_split_after_abbreviation():
    c = SentenceChunker()
    out = c.feed("My name is Mr. Smith and I need help.")
    out += c.flush()
    assert out == ["My name is Mr. Smith and I need help."]


def test_split_with_closing_quote():
    c = SentenceChunker()
    out = c.feed('He said "Sure." Then he left.')
    out += c.flush()
    assert out == ['He said "Sure."', "Then he left."]


def test_token_streaming_matches_batch():
    text = "Hi, I'm John Doe. My balance is five thousand dollars. Thanks!"
    streamed = feed_text(text)
    c = SentenceChunker()
    batch = c.feed(text) + c.flush()
    assert streamed == batch == [
        "Hi, I'm John Doe.",
        "My balance is five thousand dollars.",
        "Thanks!",
    ]


def test_flush_drains_remainder_without_punctuation():
    c = SentenceChunker()
    assert c.feed("this sentence has no end") == []
    assert c.flush() == ["this sentence has no end"]


def test_forced_split_on_runaway_buffer():
    c = SentenceChunker(max_buffer=240)
    blob = "a" * 150 + ", " + "b" * 200  # 352 chars, no sentence terminal
    out = c.feed(blob)
    # A forced split must have happened; nothing lost after flush.
    pieces = out + c.flush()
    joined = "".join(pieces)
    assert len(out) >= 1
    assert joined.count("a") == 150 and joined.count("b") == 200


def test_sanitize_strips_markdown_and_emoji():
    assert sanitize_for_tts("**bold** and _it_ `code`") == "bold and it code"
    assert sanitize_for_tts("Hi 🙂 there") == "Hi there"
    assert sanitize_for_tts("  extra   spaces  ") == "extra spaces"


def test_short_fragments_do_not_emit():
    c = SentenceChunker()
    assert c.feed("") == []
    assert c.feed("a") == []  # no boundary yet


def test_newline_is_a_boundary():
    c = SentenceChunker()
    out = c.feed("First line\nSecond line.")
    out += c.flush()
    assert out == ["First line", "Second line."]
