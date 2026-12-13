"""Application settings.

All values can be overridden with environment variables prefixed with ``VA_``
or via a ``server/.env`` file (see ``server/.env.example``).

Heavy third-party imports (torch, faster_whisper, kokoro, openai) are done
lazily inside engine ``load()`` methods so that the process can boot, serve
health checks and run unit tests without the ML stack installed.
"""
from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VA_",
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ------------------------------------------------------------------ HTTP
    api_host: str = "0.0.0.0"
    api_port: int = 8001
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # ------------------------------------------------- LLM (vLLM / OpenAI API)
    llm_base_url: str = "http://127.0.0.1:8000/v1"
    llm_model: str = "ibm-granite/granite-4.2-3b"
    llm_api_key: str = "local-dev"
    llm_max_tokens: int = 160
    llm_temperature: float = 1.0
    llm_top_p: float = 0.95
    llm_presence_penalty: float = 0.0
    llm_max_tool_rounds: int = 4
    llm_connect_timeout_s: float = 2.0
    llm_read_timeout_s: float = 25.0
    max_history_messages: int = 16
    warmup_llm: bool = True

    # ------------------------------------------------------------------- STT
    stt_model: str = "small.en"
    stt_device: str = "cuda"
    stt_compute_type: str = "int8_float16"
    stt_language: str = "en"
    # Biasing Whisper with the expected vocabulary massively improves how it
    # spells customer names. Only the three seeded profiles are known here.
    stt_initial_prompt: str = (
        "Customer onboarding call for Meridian. "
        "Customer names: John Doe, Sarah Chen, Marcus Webb."
    )
    min_utterance_ms: int = 250

    # ------------------------------------------------------------------- TTS
    tts_device: str = "cuda"
    tts_voice: str = "af_heart"
    tts_speed: float = 1.0

    # ------------------------------------------------------------------- VAD
    vad_threshold: float = 0.5          # frame voice probability threshold
    vad_start_frames: int = 3           # ~96 ms of voice to confirm speech start
    vad_end_silence_ms: int = 300       # silence before end-of-speech fires
    vad_long_end_silence_ms: int = 450  # used once the utterance is long
    long_utterance_s: float = 6.0       # what counts as "long"
    barge_in_frames: int = 4            # ~128 ms of voice to trigger barge-in
    preroll_ms: int = 240               # audio kept before speech start

    # --------------------------------------------------------- Audio formats
    mic_rate: int = 16000               # browser -> server (PCM16 mono)
    tts_rate: int = 24000               # server -> browser (PCM16 mono)

    # ------------------------------------------------------- Data / sessions
    db_path: Path = BASE_DIR / "data" / "voiceagent.db"
    session_timeout_s: int = 300        # inactivity timeout for a live socket
    session_gc_interval_s: int = 60     # registry sweep interval
    session_retain_s: int = 600         # how long ended sessions stay resumable

    # ----------------------------------------------------- Latency targets
    target_response_ms: int = 500       # informational, shown in the HUD

    @property
    def allowed_origin_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


settings = Settings()
