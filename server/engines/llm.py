"""LLM client for a vLLM (OpenAI-compatible) server, with streaming tool calls.

The tool-call delta accumulation is the fragile part of streaming function
calling: the server sends ``function.name`` once and ``function.arguments``
as string fragments, indexed by call position. ``_ToolCallAccumulator``
handles all of that plus malformed JSON arguments, so the orchestrator only
ever sees clean ``{"id", "name", "arguments"}`` dicts.
"""
from __future__ import annotations

import json
import logging
from typing import AsyncIterator

from config import Settings

log = logging.getLogger("llm")

StreamEvent = dict  # {"type": "text"|"tool_calls"|"finish", ...}


class _ToolCallAccumulator:
    """Merges streamed tool-call deltas (OpenAI protocol) into whole calls."""

    def __init__(self) -> None:
        self._items: dict[int, dict] = {}

    def add(self, delta) -> None:
        """``delta`` is an OpenAI SDK ``ChoiceDeltaToolCall``-like object."""
        idx = getattr(delta, "index", None)
        idx = 0 if idx is None else int(idx)
        item = self._items.setdefault(idx, {"id": "", "name": "", "args": ""})
        call_id = getattr(delta, "id", None)
        if call_id:
            item["id"] = call_id
        fn = getattr(delta, "function", None)
        if fn is not None:
            name = getattr(fn, "name", None)
            if name:
                # Some servers resend the full name on later chunks; keep the
                # longest seen value instead of concatenating duplicates.
                item["name"] = name if len(name) > len(item["name"]) else item["name"]
            args = getattr(fn, "arguments", None)
            if args:
                item["args"] += args

    def calls(self) -> list[dict]:
        out: list[dict] = []
        for idx in sorted(self._items):
            item = self._items[idx]
            if not item["name"]:
                continue
            raw = item["args"].strip()
            if raw:
                try:
                    arguments = json.loads(raw)
                except json.JSONDecodeError:
                    # Deliver the raw string; tool layer reports a clean error
                    # to the model instead of crashing the turn.
                    arguments = {"_raw": raw}
            else:
                arguments = {}
            out.append(
                {
                    "id": item["id"] or f"call_{idx}",
                    "name": item["name"],
                    "arguments": arguments,
                }
            )
        return out


class LLMEngine:
    """Thin async wrapper over the OpenAI client pointed at vLLM."""

    def __init__(self, cfg: Settings) -> None:
        self.cfg = cfg
        self._client = None

    def load(self) -> None:
        from openai import AsyncOpenAI  # noqa: PLC0415 - lazy

        self._client = AsyncOpenAI(
            base_url=self.cfg.llm_base_url,
            api_key=self.cfg.llm_api_key,
            timeout=self._timeout(),
            max_retries=0,
        )

    def _timeout(self):
        """Build a Timeout for whichever HTTP library the installed OpenAI
        SDK is built on.

        openai>=3 switched its HTTP layer to the ``httpx2`` fork and raises
        ``TypeError: Invalid timeout: ... got <class 'httpx.Timeout'>`` when
        handed a legacy ``httpx.Timeout`` object (and openai 1.x is the
        mirror image). We ask the SDK which library *it* imported and build
        that flavour; if detection ever fails we fall back to a plain float,
        which every SDK version accepts.
        """
        try:
            import openai._base_client as _obc  # noqa: PLC0415

            httpx = getattr(_obc, "httpx2", None) or getattr(_obc, "httpx", None)
            if httpx is not None:
                return httpx.Timeout(
                    connect=self.cfg.llm_connect_timeout_s,
                    read=self.cfg.llm_read_timeout_s,
                    write=5.0,
                    pool=self.cfg.llm_connect_timeout_s,
                )
        except Exception:  # noqa: BLE001 - float fallback below always works
            pass
        return self.cfg.llm_read_timeout_s

    @property
    def loaded(self) -> bool:
        return self._client is not None

    async def health(self) -> bool:
        """True if the vLLM server answers a models.list call."""
        if self._client is None:
            return False
        try:
            await self._client.models.list()
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("LLM health check failed: %s", exc)
            return False

    async def warmup(self, messages: list[dict], tools: list[dict] | None = None) -> None:
        """Fire one tiny request at startup so CUDA graphs, tokenizer and the
        vLLM prefix cache are hot before the first real caller speaks."""
        import time

        t0 = time.perf_counter()
        try:
            await self._client.chat.completions.create(
                model=self.cfg.llm_model,
                messages=messages,
                tools=tools,
                tool_choice="auto" if tools else None,
                max_tokens=8,
                temperature=0.0,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            )
            log.info("LLM warmup done in %.0f ms", (time.perf_counter() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001
            log.warning("LLM warmup failed (is vLLM running?): %s", exc)

    async def chat_stream(
        self, messages: list[dict], tools: list[dict] | None = None
    ) -> AsyncIterator[StreamEvent]:
        """Stream one chat completion.

        Yields:
            {"type": "text", "delta": str}               - content tokens
            {"type": "tool_calls", "calls": [...]}       - merged tool calls
            {"type": "finish", "reason": str}            - terminal
        """
        if self._client is None:
            raise RuntimeError("LLMEngine.load() was not called")

        accumulator = _ToolCallAccumulator()
        finish_reason = "stop"

        stream = await self._client.chat.completions.create(
            model=self.cfg.llm_model,
            messages=messages,
            tools=tools,
            tool_choice="auto" if tools else None,
            stream=True,
            max_tokens=self.cfg.llm_max_tokens,
            temperature=self.cfg.llm_temperature,
            top_p=self.cfg.llm_top_p,
            presence_penalty=self.cfg.llm_presence_penalty,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        try:
            async for chunk in stream:
                if not chunk.choices:
                    continue  # e.g. usage-only chunk
                choice = chunk.choices[0]
                delta = choice.delta
                if delta is not None and delta.content:
                    yield {"type": "text", "delta": delta.content}
                if delta is not None and delta.tool_calls:
                    for tc in delta.tool_calls:
                        accumulator.add(tc)
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
        finally:
            try:
                await stream.close()
            except Exception:  # noqa: BLE001 - best effort cleanup
                pass

        calls = accumulator.calls()
        if calls:
            yield {"type": "tool_calls", "calls": calls}
        yield {"type": "finish", "reason": finish_reason}
