#!/usr/bin/env bash
# Start the vLLM OpenAI-compatible server.
#
# Env overrides:
#   VLLM_MODEL    default ibm-granite/granite-4.2-3b
#   VLLM_GPU_UTIL default 0.55  (48GB: 0.55 | 24GB: 0.40 - leave room for
#                                Whisper + Kokoro on the same GPU)
#
# Alternative model (Llama): set VLLM_MODEL=meta-llama/Llama-3.1-8B-Instruct
# and VLLM_PARSER=granite_toolcall_parser
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${VLLM_MODEL:-ibm-granite/granite-4.2-3b}"
PARSER="${VLLM_PARSER:-granite_toolcall_parser}"
GPU_UTIL="${VLLM_GPU_UTIL:-0.55}"
PORT="${VLLM_PORT:-8000}"

source .venv-vllm/bin/activate

echo "Starting vLLM: $MODEL (tool parser: $PARSER, gpu_util: $GPU_UTIL, port: $PORT)"
exec vllm serve "$MODEL" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --enable-auto-tool-choice \
  --tool-call-parser "$PARSER" \
  --max-model-len 8192 \
  --max-num-seqs 16 \
  --gpu-memory-utilization "$GPU_UTIL" \
  --disable-log-requests
