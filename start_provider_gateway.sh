#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ -z "${OPENAI_API_KEY:-}" && -z "${ANTHROPIC_API_KEY:-}" ]]; then
  echo "Set OPENAI_API_KEY and/or ANTHROPIC_API_KEY before starting the gateway." >&2
  exit 1
fi
[[ -n "${OPENAI_API_KEY:-}" ]] || echo "Note: OPENAI_API_KEY not set; the 'gpt' alias will fail and 'claude' has no fallback." >&2
[[ -n "${ANTHROPIC_API_KEY:-}" ]] || echo "Note: ANTHROPIC_API_KEY not set; 'claude' and 'auto' will fall back to OpenAI." >&2
export LITELLM_LOCAL_MODEL_COST_MAP=True
# LiteLLM's startup banner has emoji; Windows' default console encoding can't print them.
export PYTHONUTF8=1
# Local learning only: bind to loopback because authentication is not configured.
exec "${PYTHON:-python3}" -c 'from litellm import run_server; run_server()' --config provider_gateway.yaml --host 127.0.0.1 --port 4000
