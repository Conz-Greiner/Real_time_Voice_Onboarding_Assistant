"""Text-to-speech engine around Kokoro-82M (Apache-2.0, 24 kHz output).

Sentence-level streaming: the orchestrator pushes one sentence at a time and
``synth()`` yields PCM16 frames as soon as they are ready, so audio reaches
the browser while the LLM is still generating later sentences.

Kokoro's pipeline API returns either ``Result`` objects (kokoro >= 0.9) or
legacy ``(graphemes, phonemes, audio)`` tuples depending on the installed
version; both shapes are handled.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import AsyncIterator

import numpy as np

from config import Settings

log = logging.getLogger("tts")

FRAME_SAMPLES = 2400  # 100 ms of 24 kHz audio per streamed frame


class TTSEngine:
    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self._pipeline = None
        self.device = "cpu"

    # ------------------------------------------------------------------ load

    def load(self) -> None:
        import torch  # noqa: PLC0415 - lazy
        from kokoro import KPipeline  # noqa: PLC0415

        t0 = time.perf_counter()
        self._pipeline = KPipeline(lang_code="a", repo_id="hexgrad/Kokoro-82M")
        self.device = "cpu"
        if self.cfg.tts_device == "cuda" and torch.cuda.is_available():
            try:
                self._pipeline.model.to("cuda")
                self.device = "cuda"
            except Exception as exc:  # noqa: BLE001 - degrade to CPU
                log.warning("Moving Kokoro to CUDA failed (%s); staying on CPU", exc)

        # Warm the model and pre-download the voice tensor.
        try:
            self._synch("Warm up complete.")
        except Exception as exc:  # noqa: BLE001
            log.warning("Kokoro warmup synth failed: %s", exc)
        log.info(
            "Kokoro-82M loaded on %s in %.0f ms (voice=%s)",
            self.device, (time.perf_counter() - t0) * 1000, self.cfg.tts_voice,
        )

    @property
    def loaded(self) -> bool:
        return self._pipeline is not None

    # ------------------------------------------------------------------ synth

    def _synch(self, text: str) -> list[np.ndarray]:
        """Blocking synthesis; returns a list of float32 mono arrays (24 kHz)."""
        arrays: list[np.ndarray] = []
        for out in self._pipeline(
            text, voice=self.cfg.tts_voice, speed=self.cfg.tts_speed
        ):
            audio = getattr(out, "audio", None)
            if audio is None and isinstance(out, tuple) and len(out) >= 3:
                audio = out[2]
            if audio is None:
                continue
            if hasattr(audio, "detach"):  # torch.Tensor
                audio = audio.detach().cpu().numpy()
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            if audio.size:
                arrays.append(audio)
        return arrays

    async def synth(self, text: str) -> AsyncIterator[bytes]:
        """Async generator yielding PCM16 mono frames (24 kHz) for one sentence."""
        if self._pipeline is None:
            raise RuntimeError("TTSEngine.load() was not called")
        text = text.strip()
        if not text:
            return

        t0 = time.perf_counter()
        arrays = await asyncio.to_thread(self._synch, text)
        log.debug(
            "TTS %.0f ms for %d chars", (time.perf_counter() - t0) * 1000, len(text)
        )

        for audio in arrays:
            pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
            step = FRAME_SAMPLES * 2  # bytes per 100 ms frame
            for i in range(0, len(pcm), step):
                yield pcm[i : i + step]
