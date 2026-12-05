"""Per-turn pipeline: STT -> LLM streaming (tool loop) -> sentence queue -> TTS -> WS audio.

Latency-critical design:

* The LLM streams tokens; each completed sentence is pushed to a queue that a
  concurrent TTS worker drains, so audio for sentence 1 is on the wire while
  the LLM still generates sentence 2+.
* Tool calls are executed inline (SQLite is sub-millisecond) and the model is
  re-queried with the results, up to ``llm_max_tool_rounds`` rounds.
* The whole turn is one asyncio task. Barge-in cancels it; every cleanup path
  (cancel, error, natural end) leaves the conversation history in a state the
  model can continue from.
* Per-stage timings are captured into ``TurnMetrics`` and emitted to the HUD.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict, dataclass, field

import agent.prompts as prompts
import agent.tools as tools
from agent.chunker import SentenceChunker

log = logging.getLogger("turn")


@dataclass
class TurnMetrics:
    turn_id: int
    user_text: str = ""
    stt_ms: float = 0.0
    llm_ttft_ms: float | None = None
    first_sentence_ms: float | None = None
    response_ms: float | None = None        # end-of-speech trigger -> first audio byte
    vad_hangover_ms: float | None = None    # silence the VAD waited for
    playback_delay_ms: float | None = None  # filled from the client
    cancelled: bool = False
    finish: str = "stop"

    def public(self) -> dict:
        return asdict(self)


class TurnRunner:
    """Runs exactly one user turn for a session."""

    def __init__(self, session) -> None:
        self.s = session  # Session (typed loosely to avoid a circular import)

    # ------------------------------------------------------------------- run

    async def run(self, audio: bytes, vad_hangover_ms: float | None) -> None:
        s = self.s
        cfg = s.ctx.settings
        m = TurnMetrics(turn_id=s.turn_id, vad_hangover_ms=vad_hangover_ms)
        t0 = time.perf_counter()

        # ---------------------------------------------------------------- STT
        text, _dur = await s.ctx.stt.transcribe(audio)
        m.stt_ms = (time.perf_counter() - t0) * 1000
        if not text:
            await s.set_state("idle")
            return

        m.user_text = text
        s.record_transcript("user", text)
        await s.send_json({"type": "user.transcript", "turnId": s.turn_id, "text": text})
        s.append_history({"role": "user", "content": text})
        log.info("turn %d stt=%.0fms text=%r", s.turn_id, m.stt_ms, text)

        # ------------------------------------------------- TTS worker + queue
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=8)
        tts_task = asyncio.create_task(self._tts_worker(queue, m, t0))
        agent_text_parts: list[str] = []
        ended_call = False

        try:
            for _round in range(cfg.llm_max_tool_rounds):
                chunker = SentenceChunker()
                round_text: list[str] = []
                calls: list[dict] = []
                finish = "stop"
                llm_t0 = time.perf_counter()

                async for ev in s.ctx.llm.chat_stream(
                    self._request_messages(), tools.TOOL_SCHEMAS
                ):
                    if ev["type"] == "text":
                        if m.llm_ttft_ms is None:
                            m.llm_ttft_ms = (time.perf_counter() - llm_t0) * 1000
                        round_text.append(ev["delta"])
                        for sentence in chunker.feed(ev["delta"]):
                            if m.first_sentence_ms is None:
                                m.first_sentence_ms = (time.perf_counter() - llm_t0) * 1000
                            await queue.put(sentence)
                    elif ev["type"] == "tool_calls":
                        calls = ev["calls"]
                    elif ev["type"] == "finish":
                        finish = ev.get("reason", "stop")

                tail = chunker.flush()
                if tail:
                    if m.first_sentence_ms is None:
                        m.first_sentence_ms = (time.perf_counter() - llm_t0) * 1000
                    await queue.put(tail)

                agent_text_parts.append("".join(round_text))
                m.finish = finish

                if calls:
                    # The assistant message must echo the tool calls back with
                    # the ORIGINAL argument encoding for the tool-role replies.
                    assistant_msg: dict = {
                        "role": "assistant",
                        "content": "".join(round_text) or None,
                        "tool_calls": [
                            {
                                "id": c["id"],
                                "type": "function",
                                "function": {
                                    "name": c["name"],
                                    "arguments": json.dumps(c["arguments"]),
                                },
                            }
                            for c in calls
                        ],
                    }
                    s.append_history(assistant_msg)

                    for c in calls:
                        prev_stage = s.flow.stage
                        await s.send_json(
                            {
                                "type": "tool.call",
                                "turnId": s.turn_id,
                                "name": c["name"],
                                "arguments": c["arguments"],
                            }
                        )
                        result, ok = await tools.execute_tool(
                            s.db, s.flow, c["name"], c["arguments"]
                        )
                        s.record_tool(c["name"], c["arguments"], result, ok)
                        if s.flow.stage != prev_stage:
                            await s.send_json(
                                {
                                    "type": "flow.state",
                                    "stage": s.flow.stage,
                                    "userName": (
                                        s.flow.verified_user or {}
                                    ).get("full_name"),
                                }
                            )
                        s.append_history(
                            {
                                "role": "tool",
                                "tool_call_id": c["id"],
                                "content": json.dumps(result),
                            }
                        )
                        if c["name"] == "end_call":
                            ended_call = True
                    continue  # model answers with the tool results

                s.append_history(
                    {"role": "assistant", "content": "".join(round_text) or "(pause)"}
                )
                break
            else:
                # Tool-round budget exhausted - wrap up instead of looping.
                s.append_history(
                    {"role": "assistant", "content": "Let me connect you with a colleague."}
                )
                await queue.put("Let me connect you with a colleague.")

            await queue.put(None)
            await tts_task

            await s.send_json(
                {"type": "agent.turn.end", "turnId": s.turn_id, "finishReason": m.finish}
            )
            await s.emit_metrics(m)

            if ended_call or s.flow.stage == "ended":
                await s.finalize_call(s.flow.outcome_hint or "completed")
            else:
                await s.set_state("idle")

        except asyncio.CancelledError:
            # Barge-in: stop TTS, keep history valid, report, re-raise so the
            # task ends in cancelled state.
            m.cancelled = True
            m.finish = "cancelled"
            tts_task.cancel()
            try:
                await tts_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            partial = " ".join(p for p in agent_text_parts if p).strip()
            # History must not end on a tool message (chat templates reject
            # that), so always close the round with an assistant message.
            s.append_history(
                {"role": "assistant", "content": partial or "(interrupted)"}
            )
            s.record_transcript("agent", partial, interrupted=True)
            await s.send_json(
                {"type": "agent.turn.end", "turnId": s.turn_id, "finishReason": "cancelled"}
            )
            await s.emit_metrics(m)
            raise

    # ------------------------------------------------------------- internals

    def _request_messages(self) -> list[dict]:
        s = self.s
        cfg = s.ctx.settings
        messages: list[dict] = [{"role": "system", "content": prompts.SYSTEM_PROMPT}]
        messages.extend(s.history[-cfg.max_history_messages :])
        user_name = (s.flow.verified_user or {}).get("full_name")
        messages.append(
            {"role": "system", "content": prompts.stage_note(s.flow.stage, user_name)}
        )
        return messages

    async def _tts_worker(
        self, queue: asyncio.Queue, m: TurnMetrics, turn_t0: float
    ) -> None:
        """Consume sentences from the queue, synthesize and stream audio."""
        s = self.s
        first = True
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                # Live caption for the transcript panel (fires when the
                # sentence is dispatched to TTS, i.e. before it is audible).
                await s.send_json(
                    {"type": "agent.sentence", "turnId": s.turn_id, "text": item}
                )
                try:
                    async for frame in s.ctx.tts.synth(item):
                        if first:
                            first = False
                            m.response_ms = (time.perf_counter() - turn_t0) * 1000
                            await s.set_state("speaking")
                        await s.send_audio(frame)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - skip bad sentence
                    log.exception("TTS failed for %r: %s", item, exc)
                    await s.send_json(
                        {"type": "error", "message": "Voice synthesis hiccup.", "fatal": False}
                    )
        except asyncio.CancelledError:
            raise
