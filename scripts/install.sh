#!/usr/bin/env bash
# One-time environment setup for the Ava voice agent (Ubuntu 22.04/24.04).
#
# Installs:
#   - system packages (espeak-ng needed by Kokoro's phonemizer)
#   - .venv-backend  (FastAPI app + Whisper + Kokoro + Silero)
#   - .venv-vllm     (vLLM server - kept separate on purpose, vLLM pins its
#                     own torch version)
#   - web/ npm dependencies
#   - SQLite database with the 3 demo profiles
#
# Usage:  bash scripts/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== Ava voice agent - environment setup =="

# ------------------------------------------------------------------ checks
if ! command -v python3 >/dev/null; then
  echo "ERROR: python3 not found (need 3.10+)."; exit 1
fi
PYVER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "Python: $PYVER"

if ! command -v nvidia-smi >/dev/null; then
  echo "WARNING: nvidia-smi not found - engines will fall back to CPU (slow)."
  echo "         Install the NVIDIA driver (>= 550) and CUDA 12.x first."
else
  nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
fi

# ------------------------------------------------------------ system deps
echo
echo "== System packages =="
if ! command -v espeak-ng >/dev/null; then
  echo "Installing espeak-ng (required by Kokoro's G2P) ..."
  sudo apt-get update -qq && sudo apt-get install -y -qq espeak-ng
else
  echo "espeak-ng already installed."
fi

# ------------------------------------------------------------- backend venv
echo
echo "== Backend virtualenv (.venv-backend) =="
if [ ! -d .venv-backend ]; then
  python3 -m venv .venv-backend
fi
.venv-backend/bin/pip install --upgrade pip -q
.venv-backend/bin/pip install -r server/requirements.txt

# --------------------------------------------------------------- vllm venv
echo
echo "== vLLM virtualenv (.venv-vllm) =="
if [ ! -d .venv-vllm ]; then
  python3 -m venv .venv-vllm
fi
.venv-vllm/bin/pip install --upgrade pip -q
.venv-vllm/bin/pip install -r requirements-vllm.txt

# ----------------------------------------------------------------- database
echo
echo "== Database =="
.venv-backend/bin/python server/scripts/init_db.py

# -------------------------------------------------------------------- web
echo
echo "== Web dependencies =="
if command -v npm >/dev/null; then
  (cd web && npm install)
else
  echo "WARNING: npm not found - install Node.js 18+ to run the web UI."
fi

cat <<'EOF'

Setup complete. Next steps:

  1. Terminal 1:  bash scripts/start_vllm.sh      # LLM server (port 8000)
  2. Terminal 2:  bash scripts/start_backend.sh   # voice backend (port 8001)
  3. Terminal 3:  bash scripts/start_web.sh       # Next.js UI (port 3000)

  Then open http://localhost:3000 and press "Start session".
  Verify the stack first with: .venv-backend/bin/python server/scripts/smoke_test.py
EOF
