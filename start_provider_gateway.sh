#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ -z "${OPENAI_API_KEY:-}" && -z "${GEMINI_API_KEY:-}" ]]; then
  echo "Set OPENAI_API_KEY and/or GEMINI_API_KEY before starting the gateway." >&2
  exit 1
fi
[[ -n "${OPENAI_API_KEY:-}" ]] || echo "Note: OPENAI_API_KEY not set; 'gpt' and 'auto' will fall back to Gemini." >&2
[[ -n "${GEMINI_API_KEY:-}" ]] || echo "Note: GEMINI_API_KEY not set; 'gemini' will fall back to OpenAI." >&2
export LITELLM_LOCAL_MODEL_COST_MAP=True
# LiteLLM's startup banner has emoji; Windows' default console encoding can't print them.
export PYTHONUTF8=1
# DATABASE_URL is the RAG scripts' pgvector database. LiteLLM also reads it, as its OWN database for
# keys and spend tracking, and then crashes on startup because the Prisma client isn't installed.
unset DATABASE_URL
# Local learning only: bind to loopback because authentication is not configured.
exec "${PYTHON:-python3}" -c 'from litellm import run_server; run_server()' --config provider_gateway.yaml --host 127.0.0.1 --port 4000
