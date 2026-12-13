#!/usr/bin/env bash
# Starts the private vLLM server. Called by deploy/vllm.service.
# Listens on 127.0.0.1 only and requires VLLM_API_KEY, so it is reachable
# solely by the FastAPI app on this host - never from the internet.
set -euo pipefail
VENV="${VENV:-/home/ubuntu/venv}"
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"

: "${VLLM_MODEL:?set VLLM_MODEL in .env}"
: "${VLLM_API_KEY:?set VLLM_API_KEY in .env}"

"$VENV/bin/python" "$APP_DIR/deploy/fix_vllm_metadata.py"

exec "$VENV/bin/vllm" serve "$VLLM_MODEL" \
  --host 127.0.0.1 \
  --port "${VLLM_PORT:-8001}" \
  --api-key "$VLLM_API_KEY" \
  --dtype "${VLLM_DTYPE:-bfloat16}" \
  --max-model-len "${VLLM_MAX_MODEL_LEN:-2048}" \
  --max-num-seqs "${VLLM_MAX_NUM_SEQS:-4}" \
  ${VLLM_EXTRA_ARGS:-}
