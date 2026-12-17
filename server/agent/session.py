"""One WebSocket session = one call.

Owns the VAD-driven turn-taking state machine:

    idle --(speech_start)--> listening --(speech_end)--> processing
      ^                                                        |
      |                                                   (first audio)
      |                                                        v
      +---------------------- idle <-- (turn done) -------- speaking

Any speech while processing/speaking triggers barge-in: the turn task is
cancelled, the client stops playback, and a new utterance starts.

Push-to-talk mode skips the VAD: ``ptt.press`` starts an utterance,
``ptt.release`` ends it.

Sessions survive a page refresh: the registry keeps them for
``session_retain_s`` and a ``session.begin`` with a ``resumeId`` rebinds the
WebSocket to the existing conversation state.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone

from agent.orchestrator import TurnMetrics, TurnRunner
from agent.tools import CallFlow
from engines.vad import ByteRing, SileroVad
from starlette.websockets import WebSocketDisconnect

log = logging.getLogger("session")

MIC_ACTIVE_STATES = ("processing", "speaking")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Session:
    def __init__(self, ctx, session_id: str | None = None, mode: str = "auto") -> None:
        self.ctx = ctx
        self.cfg = ctx.settings
        self.id = session_id or uuid.uuid4().hex[:12]
        self.mode = mode if mode in ("auto", "ptt") else "auto"

        self.ws = None
        self._gen = 0  # increments on every (re)bind; stale loops check it
        self.state = "idle"
        self.turn_id = 0
        self.turn_task: asyncio.Task | None = None

        self.history: list[dict] = []
        self.transcript_log: list[dict] = []
        self.tool_log: list[dict] = []
        self.metrics_log: list[TurnMetrics] = []

        self.flow = CallFlow()
        self.finalized = False
        self.resumed = False
        self.started_at = _utcnow()
        self.last_activity = time.monotonic()

        self._send_lock = asyncio.Lock()
        self._vad = SileroVad(self.cfg)
        self._vad.load()
        preroll_bytes = self.cfg.preroll_ms * self.cfg.mic_rate * 2 // 1000
        self._preroll = ByteRing(preroll_bytes)
        self._utterance = bytearray()
        self._hangover_ms: float | None = None

    # ------------------------------------------------------------------- run

    async def run(self, ws) -> None:
        self.ws = ws
        self._gen += 1
        gen = self._gen
        self.last_activity = time.monotonic()
        await self.send_json(
            {
                "type": "session.ready",
                "sessionId": self.id,
                "mode": self.mode,
                "resumed": self.resumed,
                "voice": self.cfg.tts_voice,
                "audioFormat": {
                    "in": {"sampleRate": self.cfg.mic_rate, "encoding": "pcm_s16le", "channels": 1},
                    "out": {"sampleRate": self.cfg.tts_rate, "encoding": "pcm_s16le", "channels": 1},
                },
            }
        )
        try:
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes")
                text = msg.get("text")
                if data:
                    await self._on_audio(data)
                elif text:
                    try:
                        control = json.loads(text)
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if isinstance(control, dict):
                        await self._on_control(control)
        except WebSocketDisconnect:
            log.debug("session %s client disconnected", self.id)
        except Exception as exc:  # noqa: BLE001
            # Loud on purpose: a crash here used to be swallowed at debug level
            # while the client just saw the connection die (close code 1006).
            log.warning("session %s receive loop crashed: %r", self.id, exc, exc_info=True)
        finally:
            if self._gen == gen:  # a newer connection took over? then skip
                if self.turn_task is not None and not self.turn_task.done():
                    self.turn_task.cancel()
                    try:
                        await self.turn_task
                    except (asyncio.CancelledError, Exception):  # noqa: BLE001
                        pass
                if self.transcript_log:
                    await self.finalize_call(self.flow.outcome_hint or "abandoned")
                else:
                    await self.finalize_call("abandoned", quiet=True)
                self.ws = None
                self.ctx.release_session(self.id)

    # ----------------------------------------------------------------- audio

    async def _on_audio(self, pcm: bytes) -> None:
        if self.flow.stage == "ended":
            return
        self.last_activity = time.monotonic()

        if self.mode == "ptt":
            if self.state == "listening":
                self._utterance.extend(pcm)
            self._preroll.push(pcm)
            return

        # Always-listening mode: VAD drives everything.
        debounce = (
            self.cfg.barge_in_frames if self.state in MIC_ACTIVE_STATES else None
        )
        events = self._vad.process(pcm, start_debounce=debounce)
        speech_started = any(e.kind == "speech_start" for e in events)
        end_event = next((e for e in events if e.kind == "speech_end"), None)

        if speech_started:
            if self.state in MIC_ACTIVE_STATES:
                await self._interrupt()
            self._utterance.clear()
            self._utterance.extend(self._preroll.snapshot())
            await self.set_state("listening")

        if self.state == "listening":
            self._utterance.extend(pcm)

        if end_event is not None and self.state == "listening":
            self._hangover_ms = self._vad.tracker.hangover_ms(end_event)
            await self._start_turn()

        self._preroll.push(pcm)

    # --------------------------------------------------------------- control

    async def _on_control(self, msg: dict) -> None:
        ctype = msg.get("type")
        self.last_activity = time.monotonic()

        if ctype == "ping":
            await self.send_json({"type": "pong", "t": msg.get("t")})

        elif ctype == "mode.set":
            new_mode = msg.get("mode")
            if new_mode not in ("auto", "ptt"):
                await self.send_json({"type": "mode.set", "ok": False, "reason": "bad mode"})
                return
            if self.state in MIC_ACTIVE_STATES:
                await self.send_json(
                    {"type": "mode.set", "ok": False, "reason": "turn active; try when idle"}
                )
                return
            self.mode = new_mode
            self._utterance.clear()
            self._vad.reset()
            await self.set_state("idle")
            await self.send_json({"type": "mode.set", "ok": True, "mode": self.mode})

        elif ctype == "ptt.press":
            if self.state in MIC_ACTIVE_STATES:
                await self._interrupt()
            if self.state in ("idle", "listening"):
                self._utterance.clear()
                self._utterance.extend(self._preroll.snapshot())
                await self.set_state("listening")

        elif ctype == "ptt.release":
            if self.state == "listening":
                await self._start_turn()

        elif ctype == "interrupt":
            if self.state in MIC_ACTIVE_STATES:
                await self._interrupt()
                await self.set_state("idle")

        elif ctype == "metrics.client":
            self._store_client_metric(msg)

        elif ctype == "session.end":
            if self.turn_task is not None and not self.turn_task.done():
                self.turn_task.cancel()
                try:
                    await self.turn_task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
                self.turn_task = None
            outcome = self.flow.outcome_hint or (
                "completed" if self.transcript_log else "abandoned"
            )
            await self.finalize_call(outcome)

        elif ctype == "session.begin":
            # Protocol violation (begin is handled pre-run); ignore politely.
            pass

        else:
            log.debug("session %s unknown control %r", self.id, ctype)

    def _store_client_metric(self, msg: dict) -> None:
        turn_id = msg.get("turnId")
        delay = msg.get("playbackDelayMs")
        if delay is None:
            return
        for m in reversed(self.metrics_log):
            if m.turn_id == turn_id:
                m.playback_delay_ms = float(delay)
                return

    # ----------------------------------------------------------------- turns

    async def _start_turn(self) -> None:
        audio = bytes(self._utterance)
        self._utterance.clear()
        min_bytes = self.cfg.mic_rate * 2 * self.cfg.min_utterance_ms // 1000
        if len(audio) < min_bytes:
            await self.set_state("idle")
            return
        self.turn_id += 1
        await self.set_state("processing")
        hangover = self._hangover_ms
        self._hangover_ms = None
        self.turn_task = asyncio.create_task(self._run_turn(audio, hangover))

    async def _run_turn(self, audio: bytes, hangover: float | None) -> None:
        try:
            await TurnRunner(self).run(audio, hangover)
        except asyncio.CancelledError:
            pass  # cleanup already handled inside the runner
        except Exception:  # noqa: BLE001
            log.exception("session %s turn crashed", self.id)
            await self.send_json(
                {"type": "error", "message": "Something went wrong on that turn.", "fatal": False}
            )
            await self.set_state("idle")
        finally:
            if self.turn_task is not None and self.turn_task.done():
                self.turn_task = None

    async def _interrupt(self) -> bool:
        """Cancel the running turn (barge-in). Returns True if one was active."""
        task = self.turn_task
        interrupted = task is not None and not task.done()
        if interrupted:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.turn_task = None
        await self.send_json({"type": "barge_in", "turnId": self.turn_id})
        log.info("session %s barge-in on turn %d", self.id, self.turn_id)
        return interrupted

    # ------------------------------------------------------------------ flow

    async def set_state(self, value: str) -> None:
        if self.state == value:
            return
        self.state = value
        await self.send_json({"type": "state", "value": value})

    def append_history(self, message: dict) -> None:
        self.history.append(message)

    def record_transcript(self, role: str, text: str, interrupted: bool = False) -> None:
        self.transcript_log.append(
            {"role": role, "text": text, "at": _utcnow(), "interrupted": interrupted}
        )

    def record_tool(self, name: str, arguments: dict, result: dict, ok: bool) -> None:
        self.tool_log.append(
            {"name": name, "arguments": arguments, "result": result, "ok": ok, "at": _utcnow()}
        )

    async def emit_metrics(self, m: TurnMetrics) -> None:
        self.metrics_log.append(m)
        await self.send_json({"type": "metrics", "turnId": m.turn_id, "metrics": m.public()})
        log.info(
            "turn %d done: stt=%.0f ttft=%.0f sent1=%.0f resp=%.0f hang=%.0f cancel=%s",
            m.turn_id, m.stt_ms,
            m.llm_ttft_ms or 0, m.first_sentence_ms or 0,
            m.response_ms or 0, m.vad_hangover_ms or 0, m.cancelled,
        )

    # -------------------------------------------------------------- finalize

    async def finalize_call(self, outcome: str, quiet: bool = False) -> None:
        if self.finalized:
            return
        self.finalized = True
        ended_at = _utcnow()
        try:
            start = datetime.fromisoformat(self.started_at)
            duration_s = max(0.0, (datetime.now(timezone.utc) - start).total_seconds())
        except ValueError:
            duration_s = 0.0

        completed = [m for m in self.metrics_log if m.response_ms is not None]
        avg_response = (
            sum(m.response_ms for m in completed) / len(completed) if completed else None
        )
        summary = {
            "callId": self.id,
            "startedAt": self.started_at,
            "endedAt": ended_at,
            "durationS": round(duration_s, 1),
            "outcome": outcome,
            "userName": (self.flow.verified_user or {}).get("full_name"),
            "verified": self.flow.verified_user is not None,
            "turns": len(self.transcript_log),
            "avgResponseMs": round(avg_response, 0) if avg_response else None,
            "transcript": self.transcript_log,
            "toolCalls": self.tool_log,
        }
        try:
            import db.repo as repo

            await repo.save_call(
                self.db,
                call_id=self.id,
                started_at=self.started_at,
                ended_at=ended_at,
                duration_s=duration_s,
                user_name=summary["userName"],
                verified=summary["verified"],
                outcome=outcome,
                turn_count=summary["turns"],
                avg_response_ms=avg_response,
                transcript=self.transcript_log,
                tool_calls=self.tool_log,
            )
        except Exception:  # noqa: BLE001 - persistence must not break hangup
            log.exception("failed to persist call summary")

        if not quiet:
            await self.send_json({"type": "call.summary", "call": summary})
        await self.set_state("ended")
        log.info("session %s finalized outcome=%s turns=%d", self.id, outcome, summary["turns"])

    # ------------------------------------------------------------- transport

    @property
    def db(self):
        return self.ctx.db

    async def send_json(self, payload: dict) -> None:
        if self.ws is None:
            return
        try:
            async with self._send_lock:
                await self.ws.send_text(json.dumps(payload, ensure_ascii=False))
        except Exception:  # noqa: BLE001 - client gone; receive loop will notice
            log.debug("send_json failed (client gone?)", exc_info=True)

    async def send_audio(self, frame: bytes) -> None:
        if self.ws is None:
            return
        try:
            async with self._send_lock:
                await self.ws.send_bytes(frame)
        except Exception:  # noqa: BLE001
            log.debug("send_audio failed (client gone?)", exc_info=True)
