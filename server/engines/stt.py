"""Speech-to-text engine around faster-whisper (CTranslate2 backend).

Design notes:
* One short utterance per call; beam_size=1 (greedy) and
  ``condition_on_previous_text=False`` give the lowest latency and avoid
  hallucination loops on silence.
* ``initial_prompt`` biases the model towards the seeded customer names -
  the single biggest accuracy lever for name spelling.
* Inference runs in ``asyncio.to_thread``; CTranslate2 releases the GIL while
  computing, so the event loop stays responsive.
"""
from __future__ import annotations

import asyncio
import logging
import time

import numpy as np

from config import Settings

log = logging.getLogger("stt")


class STTEngine:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self._model = None
        self.device = "cpu"

    # ------------------------------------------------------------------ load

    def load(self) -> None:
        from faster_whisper import WhisperModel  # noqa: PLC0415 - lazy

        t0 = time.perf_counter()
        device = self.cfg.stt_device
        compute = self.cfg.stt_compute_type
        if device == "cuda":
            try:
                self._model = WhisperModel(
                    self.cfg.stt_model, device="cuda", compute_type=compute
                )
                self.device = "cuda"
            except Exception as exc:  # noqa: BLE001 - degrade, don't die
                log.warning("CUDA init for Whisper failed (%s); using CPU int8", exc)
                self._model = None
        if self._model is None:
            self._model = WhisperModel(self.cfg.stt_model, device="cpu", compute_type="int8")
            self.device = "cpu"

        # Warm the model so the first real utterance is not the slow one.
        silence = np.zeros(self.cfg.mic_rate // 2, dtype=np.float32)
        self._model.transcribe(
            silence, language=self.cfg.stt_language, beam_size=1,
            condition_on_previous_text=False,
        )
        log.info(
            "Whisper '%s' loaded on %s in %.0f ms",
            self.cfg.stt_model, self.device, (time.perf_counter() - t0) * 1000,
        )

    @property
    def loaded(self) -> bool:
        return self._model is not None

    # ------------------------------------------------------------ transcribe

    async def transcribe(self, pcm: bytes) -> tuple[str, float]:
        """Transcribe PCM16 audio; returns (text, duration_ms)."""
        if self._model is None:
            raise RuntimeError("STTEngine.load() was not called")

        samples = np.frombuffer(pcm, dtype=np.int16)
        duration_ms = len(samples) * 1000 / self.cfg.mic_rate
        if duration_ms < self.cfg.min_utterance_ms:
            return "", duration_ms

        audio = samples.astype(np.float32) / 32768.0

        def _run() -> str:
            segments, _info = self._model.transcribe(
                audio,
                language=self.cfg.stt_language,
                beam_size=1,
                condition_on_previous_text=False,
                initial_prompt=self.cfg.stt_initial_prompt or None,
            )
            return " ".join(s.text.strip() for s in segments).strip()

        t0 = time.perf_counter()
        text = await asyncio.to_thread(_run)
        elapsed = (time.perf_counter() - t0) * 1000
        log.debug("STT %.0f ms for %.1fs audio -> %r", elapsed, duration_ms / 1000, text)
        return text, duration_ms
