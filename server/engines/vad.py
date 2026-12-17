"""Voice activity detection.

This module owns three concerns:

1. ``FrameAssembler``  - re-chunks arbitrary PCM16 byte chunks into fixed
   512-sample float32 frames (Silero v5 frame sizes: 256/512/768/1024).
2. ``ByteRing``       - fixed-capacity pre-roll buffer (bytes) used to capture
   the onset of speech that happened before VAD confirmed the start.
3. ``VoiceActivityTracker`` - a deterministic, dependency-free state machine
   fed with per-frame voice probabilities. It emits ``speech_start`` /
   ``speech_end`` events and supports a stricter debounce for barge-in.

``SileroVad`` glues them to the actual torch model.

IMPORTANT (production gotcha): the Silero model is recurrent - its hidden
state persists across ``forward()`` calls. One model instance MUST NOT be
shared between concurrent sessions, so every session gets its own
``SileroVad`` (and therefore its own model instance).
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("vad")

FRAME_SAMPLES = 512           # 32 ms at 16 kHz
FRAME_MS = FRAME_SAMPLES * 1000 // 16000  # 32


@dataclass(frozen=True)
class VadEvent:
    kind: str  # "speech_start" | "speech_end"
    t: float   # time.perf_counter() when the event fired


class FrameAssembler:
    """Turn arbitrary-sized PCM16 chunks into fixed 512-sample float32 frames."""

    def __init__(self, frame_size: int = FRAME_SAMPLES) -> None:
        self.frame_size = frame_size
        self._carry = np.empty(0, dtype=np.float32)

    def push(self, pcm: bytes) -> list[np.ndarray]:
        if pcm:
            samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            data = np.concatenate([self._carry, samples])
        else:
            data = self._carry
        n_frames = len(data) // self.frame_size
        frames = [
            data[i : i + self.frame_size]
            for i in range(0, n_frames * self.frame_size, self.frame_size)
        ]
        self._carry = data[n_frames * self.frame_size :].copy()
        return frames

    def reset(self) -> None:
        self._carry = np.empty(0, dtype=np.float32)


class ByteRing:
    """Bounded byte buffer that keeps the most recent ``capacity`` bytes."""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._chunks: list[bytes] = []
        self._size = 0

    def push(self, data: bytes) -> None:
        if not data:
            return
        self._chunks.append(data)
        self._size += len(data)
        # Evict from the front until within capacity; when the first chunk
        # holds more than the excess, trim it partially instead of dropping it.
        while self._size > self.capacity:
            drop = self._chunks[0]
            excess = self._size - self.capacity
            if len(drop) <= excess:
                self._chunks.pop(0)
                self._size -= len(drop)
            else:
                self._chunks[0] = drop[excess:]
                self._size -= excess

    def snapshot(self) -> bytes:
        return b"".join(self._chunks)

    def clear(self) -> None:
        self._chunks.clear()
        self._size = 0

    def __len__(self) -> int:
        return self._size


class VoiceActivityTracker:
    """Deterministic speech-state machine driven by frame probabilities.

    Parameters
    ----------
    threshold:
        Frame voice probability at or above which a frame counts as voiced.
    start_frames:
        Consecutive voiced frames required to confirm speech start
        (default debounce). ~32 ms per frame.
    end_frames:
        Consecutive silent frames required to confirm end-of-speech.
    long_end_frames:
        Like ``end_frames`` but used once the utterance exceeded
        ``long_utterance_frames`` - slow speakers get more hangover.
    barge_in_frames:
        Stricter debounce applied by the caller while the assistant is
        speaking, to avoid false interrupts from echo clicks.
    """

    def __init__(
        self,
        threshold: float,
        start_frames: int,
        end_frames: int,
        long_end_frames: int,
        barge_in_frames: int,
        long_utterance_frames: int,
    ) -> None:
        self.threshold = threshold
        self.start_frames = max(1, start_frames)
        self.end_frames = max(1, end_frames)
        self.long_end_frames = max(self.end_frames, long_end_frames)
        self.barge_in_frames = max(1, barge_in_frames)
        self.long_utterance_frames = long_utterance_frames

        self.in_speech = False
        self._voiced_run = 0
        self._silence_run = 0
        self._utterance_frames = 0
        self.last_voiced_at: float | None = None
        self.speech_started_at: float | None = None

    def feed(self, prob: float, start_debounce: int | None = None) -> list[VadEvent]:
        """Feed one frame probability; returns any events that fired."""
        events: list[VadEvent] = []
        voiced = prob >= self.threshold
        now = time.perf_counter()

        if voiced:
            self._voiced_run += 1
            self._silence_run = 0
            self.last_voiced_at = now
        else:
            self._silence_run += 1
            self._voiced_run = 0

        if not self.in_speech:
            debounce = start_debounce if start_debounce is not None else self.start_frames
            if voiced and self._voiced_run >= debounce:
                self.in_speech = True
                self._utterance_frames = 0
                self.speech_started_at = now
                events.append(VadEvent("speech_start", now))
        else:
            self._utterance_frames += 1
            end_frames = (
                self.long_end_frames
                if self._utterance_frames > self.long_utterance_frames
                else self.end_frames
            )
            if self._silence_run >= end_frames:
                self.in_speech = False
                events.append(VadEvent("speech_end", now))

        return events

    def hangover_ms(self, end_event: VadEvent) -> float | None:
        """Silence duration between the last voiced frame and an end event."""
        if self.last_voiced_at is None:
            return None
        return max(0.0, (end_event.t - self.last_voiced_at) * 1000.0)


class SileroVad:
    """Per-session Silero VAD engine (see module docstring for why it is
    per-session: the torch model keeps recurrent state).

    All torch imports happen inside :meth:`load` so the module can be imported
    on machines without the ML stack (tests, CI).
    """

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.assembler = FrameAssembler(FRAME_SAMPLES)
        self.tracker = VoiceActivityTracker(
            threshold=cfg.vad_threshold,
            start_frames=cfg.vad_start_frames,
            end_frames=max(1, round(cfg.vad_end_silence_ms / FRAME_MS)),
            long_end_frames=max(1, round(cfg.vad_long_end_silence_ms / FRAME_MS)),
            barge_in_frames=cfg.barge_in_frames,
            long_utterance_frames=round(cfg.long_utterance_s * 1000 / FRAME_MS),
        )
        self._torch = None
        self._model = None

    def load(self) -> None:
        import torch  # noqa: PLC0415 - lazy on purpose
        from silero_vad import load_silero_vad  # noqa: PLC0415

        t0 = time.perf_counter()
        self._torch = torch
        self._model = load_silero_vad(onnx=False)
        log.info(
            "Silero VAD loaded in %.0f ms (threshold=%.2f, end_silence=%d ms)",
            (time.perf_counter() - t0) * 1000,
            self.cfg.vad_threshold,
            self.cfg.vad_end_silence_ms,
        )

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def process(self, pcm: bytes, start_debounce: int | None = None) -> list[VadEvent]:
        """Feed one PCM16 chunk; returns any VAD events that fired."""
        if self._model is None:
            raise RuntimeError("SileroVad.load() was not called")

        events: list[VadEvent] = []
        torch = self._torch
        with torch.no_grad():
            for frame in self.assembler.push(pcm):
                # silero-vad >= 5.1.2 requires the sample rate as a second
                # argument: forward(x, sr). Calling model(frame) alone raises
                # RuntimeError("forward() is missing value for argument 'sr'")
                # and kills the session's receive loop on the first audio frame.
                prob = float(self._model(torch.from_numpy(frame), self.cfg.mic_rate))
                events.extend(self.tracker.feed(prob, start_debounce))
        return events

    def reset(self) -> None:
        self.assembler.reset()
        self.tracker = VoiceActivityTracker(
            threshold=self.cfg.vad_threshold,
            start_frames=self.cfg.vad_start_frames,
            end_frames=max(1, round(self.cfg.vad_end_silence_ms / FRAME_MS)),
            long_end_frames=max(1, round(self.cfg.vad_long_end_silence_ms / FRAME_MS)),
            barge_in_frames=self.cfg.barge_in_frames,
            long_utterance_frames=round(self.cfg.long_utterance_s * 1000 / FRAME_MS),
        )
