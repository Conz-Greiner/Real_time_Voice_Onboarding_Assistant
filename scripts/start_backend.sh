#!/usr/bin/env bash
# Start the voice backend (FastAPI + WebSocket) on port 8002.
#
# The LD_LIBRARY_PATH dance exposes the pip-installed cuDNN/cuBLAS to
# CTranslate2 (faster-whisper GPU mode). Without it you get:
#   "libcublas.so.12: cannot open shared object file"
set -euo pipefail
cd "$(dirname "$0")/.."

source .venv-backend/bin/activate

NV_LIBS="$(python - <<'PY' 2>/dev/null || true
import os
paths = []
for pkg in ("nvidia.cudnn", "nvidia.cublas"):
    try:
        mod = __import__(pkg, fromlist=["lib"])
        paths.append(os.path.join(os.path.dirname(mod.__file__), "lib"))
    except Exception:
        pass
print(":".join(paths))
PY
)"
export LD_LIBRARY_PATH="${NV_LIBS}:${LD_LIBRARY_PATH:-}"

export VA_API_HOST="${VA_API_HOST:-0.0.0.0}"
export VA_API_PORT="${VA_API_PORT:-8002}"

echo "Starting voice backend on ${VA_API_HOST}:${VA_API_PORT}"
cd server
exec python -m uvicorn app:app --host "$VA_API_HOST" --port "$VA_API_PORT" --log-level info
