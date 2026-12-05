"""Test bootstrap: put the server/ directory on sys.path.

The unit tests deliberately avoid the ML stack (torch, faster-whisper,
kokoro, openai are all lazy imports inside the engines). Required here:
numpy, pydantic-settings, aiosqlite, pytest.
"""
from __future__ import annotations

import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))
