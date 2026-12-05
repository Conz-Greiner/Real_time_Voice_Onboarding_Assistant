"""FastAPI application: WebSocket endpoint, health, call history API.

Run from the ``server/`` directory:

    uvicorn app:app --host 0.0.0.0 --port 8001

or ``python app.py``.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware

import agent.prompts as prompts
import agent.tools as tools
import db.repo as repo
from agent.session import Session
from config import settings
from db.database import connect, seed
from engines.llm import LLMEngine
from engines.stt import STTEngine
from engines.tts import TTSEngine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("app")


class AppContext:
    """Shared singletons: settings, db connection, engines, session registry."""

    def __init__(self) -> None:
        self.settings = settings
        self.db = None
        self.stt = STTEngine(settings)
        self.tts = TTSEngine(settings)
        self.llm = LLMEngine(settings)
        self.sessions: dict[str, Session] = {}
        self._gc_task: asyncio.Task | None = None
        self.started_at = time.time()

    async def startup(self) -> None:
        self.db = await connect(settings.db_path)
        await seed(self.db)

        for name, engine in (("stt", self.stt), ("tts", self.tts)):
            try:
                t0 = time.perf_counter()
                engine.load()
                log.info("%s ready in %.0f ms", name.upper(), (time.perf_counter() - t0) * 1000)
            except Exception as exc:  # noqa: BLE001
                log.error("%s engine failed to load: %s", name.upper(), exc)

        self.llm.load()
        llm_ok = await self.llm.health()
        if not llm_ok:
            log.error(
                "vLLM unreachable at %s - start it with scripts/start_vllm.sh. "
                "The app runs but turns will fail.",
                settings.llm_base_url,
            )
        elif settings.warmup_llm:
            warmup_messages = [
                {"role": "system", "content": prompts.SYSTEM_PROMPT},
                {
                    "role": "system",
                    "content": prompts.stage_note("greeting", None),
                },
                {"role": "user", "content": "Hello"},
            ]
            await self.llm.warmup(warmup_messages, tools.TOOL_SCHEMAS)

        self._gc_task = asyncio.create_task(self._gc_loop())

    async def shutdown(self) -> None:
        if self._gc_task is not None:
            self._gc_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._gc_task
        for session in list(self.sessions.values()):
            if session.turn_task is not None and not session.turn_task.done():
                session.turn_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await session.turn_task
        if self.db is not None:
            await self.db.close()

    async def _gc_loop(self) -> None:
        """Expire resumable sessions and drop idle live sockets."""
        while True:
            await asyncio.sleep(self.settings.session_gc_interval_s)
            now = time.monotonic()
            for sid, session in list(self.sessions.items()):
                if session.ws is None:
                    if now - session.last_activity > self.settings.session_retain_s:
                        self.sessions.pop(sid, None)
                        log.info("gc: expired resumable session %s", sid)
                elif now - session.last_activity > self.settings.session_timeout_s:
                    with contextlib.suppress(Exception):
                        await session.ws.close()
                        self.sessions.pop(sid, None)
                        log.info("gc: closed idle session %s", sid)

    # -------------------------------------------------------------- sessions

    async def get_or_create_session(self, begin: dict) -> Session:
        resume_id = begin.get("resumeId")
        mode = begin.get("mode") or "auto"
        if resume_id:
            existing = self.sessions.get(str(resume_id))
            if existing is not None and not existing.finalized:
                # A new socket took over: kill any turn still running for the
                # old (now dead) connection, its audio is lost anyway.
                if existing.turn_task is not None and not existing.turn_task.done():
                    existing.turn_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await existing.turn_task
                    existing.turn_task = None
                existing.resumed = True
                if existing.mode != mode and existing.state not in ("processing", "speaking"):
                    existing.mode = mode if mode in ("auto", "ptt") else existing.mode
                existing.last_activity = time.monotonic()
                log.info("resuming session %s (%d turns of history)",
                         existing.id, len(existing.history))
                return existing
        session = Session(self, mode=mode)
        self.sessions[session.id] = session
        return session

    def release_session(self, session_id: str) -> None:
        # Keep the session resumable; the GC task expires it later.
        session = self.sessions.get(session_id)
        if session is not None and session.finalized:
            self.sessions[session_id] = session  # stays for resume until GC


ctx = AppContext()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    await ctx.startup()
    try:
        yield
    finally:
        await ctx.shutdown()


app = FastAPI(title="Ava - Real-Time Voice Onboarding Agent", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
async def root() -> dict:
    return {
        "name": "Ava Voice Agent",
        "uptimeS": round(time.time() - ctx.started_at, 1),
        "docs": "/docs",
        "ws": "/ws",
    }


@app.get("/api/health")
async def health() -> dict:
    llm_ok = await ctx.llm.health() if ctx.llm.loaded else False
    return {
        "status": "ok" if (ctx.stt.loaded and ctx.tts.loaded and llm_ok) else "degraded",
        "stt": {"loaded": ctx.stt.loaded, "model": settings.stt_model, "device": ctx.stt.device},
        "tts": {"loaded": ctx.tts.loaded, "voice": settings.tts_voice, "device": ctx.tts.device},
        "llm": {"ok": llm_ok, "model": settings.llm_model, "baseUrl": settings.llm_base_url},
        "db": ctx.db is not None,
        "sessions": {"active": sum(1 for s in ctx.sessions.values() if s.ws is not None),
                     "resumable": len(ctx.sessions)},
        "targetResponseMs": settings.target_response_ms,
    }


@app.get("/api/calls")
async def list_calls(limit: int = 50) -> dict:
    if ctx.db is None:
        raise HTTPException(status_code=503, detail="database not ready")
    return {"calls": await repo.list_calls(ctx.db, limit=min(limit, 200))}


@app.get("/api/calls/{call_id}")
async def get_call(call_id: str) -> dict:
    if ctx.db is None:
        raise HTTPException(status_code=503, detail="database not ready")
    call = await repo.get_call(ctx.db, call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="call not found")
    return {"call": call}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()

    # Protocol: the first text frame must be {"type": "session.begin", ...}.
    # Tolerate stray binary frames arriving before it.
    begin: dict | None = None
    try:
        for _ in range(10):
            raw = await asyncio.wait_for(websocket.receive(), timeout=15)
            if raw["type"] == "websocket.disconnect":
                return
            text = raw.get("text")
            if not text:
                continue
            data = json.loads(text)
            if isinstance(data, dict) and data.get("type") == "session.begin":
                begin = data
                break
    except (asyncio.TimeoutError, json.JSONDecodeError, ValueError):
        await websocket.close(code=1002, reason="session.begin timeout")
        return
    if begin is None:
        await websocket.close(code=1002, reason="expected session.begin")
        return

    session = await ctx.get_or_create_session(begin)
    await session.run(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.api_host, port=settings.api_port, log_level="info")
