#!/usr/bin/env bash
# One command to run Treasury Terminal inside a Coder workspace (or any Linux box):
#   bash scripts/coder_setup.sh
# Keys come from Coder Secrets as env vars: MONGODB_URI, GEMINI_API_KEY (optional).
# Without an LLM key the agent runs in rule-based mode; local Gemma needs Ollama (laptop demo).
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { curl -LsSf https://astral.sh/uv/install.sh | sh; export PATH="$HOME/.local/bin:$PATH"; }
uv sync --frozen
if [ -z "${LLM_PROVIDER:-}" ]; then
  if curl -s -m 2 "${OLLAMA_URL:-http://localhost:11434}/api/version" >/dev/null; then export LLM_PROVIDER=ollama
  elif [ -n "${GEMINI_API_KEY:-}" ]; then export LLM_PROVIDER=gemini LLM_MODEL="${LLM_MODEL:-gemini-2.5-flash}"
  else export LLM_PROVIDER=none; fi
fi
echo "LLM_PROVIDER=$LLM_PROVIDER  Atlas: ${MONGODB_URI:+configured}${MONGODB_URI:-not set}" | sed 's#mongodb[^ ]*#configured#'
uv run python -m engine.pipeline
exec uv run uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
