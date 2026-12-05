"""Offline smoke test for the full speech stack (run on the GPU box).

Verifies, with timings:
  1. SQLite seed data is queryable.
  2. TTS synthesizes audio (Kokoro).
  3. STT transcribes that audio back (round-trip through Whisper).
  4. The LLM (vLLM) answers with a tool call when asked for a balance.

Usage (from project root):
    .venv-backend/bin/python server/scripts/smoke_test.py
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import agent.prompts as prompts  # noqa: E402
import agent.tools as tools  # noqa: E402
import db.repo as repo  # noqa: E402
from config import settings  # noqa: E402
from db.database import connect, seed  # noqa: E402
from engines.llm import LLMEngine  # noqa: E402
from engines.stt import STTEngine  # noqa: E402
from engines.tts import TTSEngine  # noqa: E402


def _ok(label: str, passed: bool, extra: str = "") -> bool:
    mark = "PASS" if passed else "FAIL"
    print(f"  [{mark}] {label}{(' - ' + extra) if extra else ''}")
    return passed


async def main() -> int:
    print("== Ava voice agent smoke test ==\n")
    all_ok = True

    print("1. Database")
    db = await connect(settings.db_path)
    await seed(db)
    users = await repo.fetch_users(db)
    all_ok &= _ok("3 users seeded", len(users) == 3, ", ".join(u["full_name"] for u in users))

    print("\n2. TTS (Kokoro)")
    tts = TTSEngine(settings)
    tts.load()
    t0 = time.perf_counter()
    frames = [f async for f in tts.synth("Hello, my name is John Doe.")]
    tts_ms = (time.perf_counter() - t0) * 1000
    audio = b"".join(frames)
    all_ok &= _ok(
        "synthesis", len(audio) > 16000, f"{len(audio) / 2 / 24000:.2f}s audio in {tts_ms:.0f} ms"
    )

    print("\n3. STT (faster-whisper)")
    stt = STTEngine(settings)
    stt.load()
    # TTS output is 24 kHz PCM16; Whisper wants 16 kHz - downsample 3:2.
    import numpy as np

    a24 = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
    a16 = np.interp(
        np.linspace(0, len(a24) - 1, int(len(a24) * 16000 / 24000)), np.arange(len(a24)), a24
    )
    t0 = time.perf_counter()
    text, _ = await stt.transcribe((np.clip(a16, -1, 1) * 32767).astype(np.int16).tobytes())
    stt_ms = (time.perf_counter() - t0) * 1000
    all_ok &= _ok("round-trip transcription", "john" in text.lower(), f"{stt_ms:.0f} ms -> {text!r}")

    print("\n4. LLM tool calling (vLLM)")
    llm = LLMEngine(settings)
    llm.load()
    if not await llm.health():
        _ok("vLLM reachable", False, f"{settings.llm_base_url} (start scripts/start_vllm.sh)")
        all_ok = False
    else:
        messages = [
            {"role": "system", "content": prompts.SYSTEM_PROMPT},
            {"role": "system", "content": prompts.stage_note("greeting", None)},
            {"role": "user", "content": "Hi, my name is John Doe. What is my balance?"},
        ]
        t0 = time.perf_counter()
        tool_calls: list[dict] = []
        ttft = None
        async for ev in llm.chat_stream(messages, tools.TOOL_SCHEMAS):
            if ev["type"] == "text" and ttft is None:
                ttft = (time.perf_counter() - t0) * 1000
            if ev["type"] == "tool_calls":
                tool_calls = ev["calls"]
        all_ok &= _ok(
            "tool call requested",
            any(c["name"] == "lookup_user" for c in tool_calls),
            f"ttft={ttft and round(ttft)} ms calls={[c['name'] for c in tool_calls]}",
        )
        if tool_calls:
            c = tool_calls[0]
            result, ok = await tools.execute_tool(db, tools.CallFlow(), c["name"], c["arguments"])
            all_ok &= _ok(
                "tool executes", ok and result.get("found"), f"balance={result.get('account', {}).get('balance_usd')}"
            )

    await db.close()
    print("\n" + ("ALL CHECKS PASSED" if all_ok else "SOME CHECKS FAILED"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
