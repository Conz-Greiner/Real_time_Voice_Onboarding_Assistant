"""VAD plumbing: FrameAssembler, ByteRing, VoiceActivityTracker."""
from __future__ import annotations

import numpy as np

from engines.vad import ByteRing, FrameAssembler, VoiceActivityTracker


def pcm_of(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()


# --------------------------------------------------------------------- frames


def test_frame_assembler_exact_frame():
    fa = FrameAssembler(512)
    frames = fa.push(pcm_of(np.zeros(512, dtype=np.float32)))
    assert len(frames) == 1 and len(frames[0]) == 512


def test_frame_assembler_carries_remainder():
    fa = FrameAssembler(512)
    frames = fa.push(pcm_of(np.zeros(300, dtype=np.float32)))
    assert frames == []
    frames = fa.push(pcm_of(np.zeros(700, dtype=np.float32)))
    # 300 + 700 = 1000 samples -> one 512 frame, 488 carried.
    assert len(frames) == 1
    frames = fa.push(pcm_of(np.zeros(24, dtype=np.float32)))
    # 488 + 24 = 512 -> second frame.
    assert len(frames) == 1 and len(frames[0]) == 512
    assert fa.push(b"") == []


def test_frame_assembler_reset():
    fa = FrameAssembler(512)
    fa.push(pcm_of(np.zeros(100, dtype=np.float32)))
    fa.reset()
    assert fa.push(pcm_of(np.zeros(100, dtype=np.float32))) == []


# ----------------------------------------------------------------------- ring


def test_byte_ring_keeps_tail():
    r = ByteRing(100)
    r.push(b"a" * 60)
    r.push(b"b" * 60)  # total 120 > 100
    snap = r.snapshot()
    assert len(snap) <= 100
    assert snap.endswith(b"b" * 59) or snap.endswith(b"b" * 60)


def test_byte_ring_single_oversized_push():
    r = ByteRing(50)
    r.push(b"x" * 150)
    assert len(r) == 50
    assert r.snapshot() == b"x" * 50


def test_byte_ring_clear_and_empty_push():
    r = ByteRing(50)
    r.push(b"abc")
    r.push(b"")
    assert len(r) == 3
    r.clear()
    assert len(r) == 0 and r.snapshot() == b""


# -------------------------------------------------------------------- tracker


def make_tracker(**kw) -> VoiceActivityTracker:
    params = dict(
        threshold=0.5,
        start_frames=3,
        end_frames=5,
        long_end_frames=8,
        barge_in_frames=4,
        long_utterance_frames=10,
    )
    params.update(kw)
    return VoiceActivityTracker(**params)


def test_start_requires_debounce_frames():
    t = make_tracker()
    assert t.feed(0.9) == []
    assert t.feed(0.9) == []
    events = t.feed(0.9)
    assert [e.kind for e in events] == ["speech_start"]


def test_end_requires_silence_frames():
    t = make_tracker()
    for _ in range(3):
        t.feed(0.9)
    for i in range(4):  # not enough silence yet
        assert t.feed(0.1) == []
    events = t.feed(0.1)
    assert [e.kind for e in events] == ["speech_end"]


def test_voiced_frame_resets_silence_run():
    t = make_tracker()
    for _ in range(3):
        t.feed(0.9)
    for _ in range(4):
        t.feed(0.1)
    t.feed(0.9)  # voice again -> silence run resets
    for i in range(4):
        assert t.feed(0.1) == []
    assert [e.kind for e in t.feed(0.1)] == ["speech_end"]


def test_barge_in_debounce_is_stricter():
    t = make_tracker()
    t.feed(0.9)
    t.feed(0.9)
    t.feed(0.9)  # 3 voiced frames: default debounce fires...
    # ...but with start_debounce=4 (barge-in path) 3 frames are not enough.
    t2 = make_tracker()
    assert t2.feed(0.9, start_debounce=4) == []
    assert t2.feed(0.9, start_debounce=4) == []
    assert t2.feed(0.9, start_debounce=4) == []
    assert [e.kind for e in t2.feed(0.9, start_debounce=4)] == ["speech_start"]


def test_long_utterance_uses_longer_hangover():
    t = make_tracker()  # long_utterance_frames=10, long_end_frames=8
    for _ in range(3):
        t.feed(0.9)
    for _ in range(20):  # utterance way past "long"
        t.feed(0.9)
    for i in range(7):  # 7 silences < long_end_frames(8)
        assert t.feed(0.1) == []
    assert [e.kind for e in t.feed(0.1)] == ["speech_end"]


def test_hangover_ms_none_before_any_voice():
    from engines.vad import VadEvent

    t = make_tracker()
    assert t.hangover_ms(VadEvent("speech_end", 0.0)) is None


def test_hangover_ms_nonnegative_after_voice():
    from engines.vad import VadEvent

    t = make_tracker()
    for _ in range(3):
        t.feed(0.9)
    for _ in range(5):
        events = t.feed(0.1)
    end = next(e for e in events if e.kind == "speech_end")
    assert t.hangover_ms(end) >= 0.0
