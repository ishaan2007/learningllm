"""
Talk to the local LiteLLM gateway (learningllm/provider_gateway.yaml) instead of calling Gemini directly.
The gateway holds the provider keys; this side needs no API key.

  embed(texts, embedder)   -> POST /v1/embeddings        (see EMBEDDERS)
  chat(prompt, model)      -> POST /v1/chat/completions  (aliases: gemini, gpt, auto)

Env var: LLM_GATEWAY_URL (default http://127.0.0.1:4000/v1)
"""

import json
import os
import urllib.error
import urllib.request

GATEWAY_URL = os.environ.get("LLM_GATEWAY_URL", "http://127.0.0.1:4000/v1").rstrip("/")
BATCH = 50

# Each embedding model has its own vector space, so it gets its own table.
# Never compare a query vector from one embedder with chunks from another.
# nomic-embed-text was trained with these task prefixes and retrieves noticeably worse without them.
EMBEDDERS = {
    "gemini": {"alias": "gemini-embedding", "table": "chunks", "doc_prefix": "", "query_prefix": ""},
    "local": {"alias": "local-embedding", "table": "chunks_local",
              "doc_prefix": "search_document: ", "query_prefix": "search_query: "},
}

# Dummy key: the learning gateway is loopback-only and has no client auth.
_HEADERS = {"Content-Type": "application/json", "Authorization": "Bearer local-learning"}


class GatewayError(RuntimeError):
    pass


def _post(path, body):
    req = urllib.request.Request(GATEWAY_URL + path, json.dumps(body).encode(), _HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            msg = json.loads(raw)["error"]["message"]
        except Exception:
            msg = raw
        raise GatewayError(f"Gateway returned {e.code}: {msg[:400]}") from None
    except urllib.error.URLError:
        raise GatewayError(f"Can't reach the LLM gateway at {GATEWAY_URL}. Start it with "
                           "learningllm/start_provider_gateway.sh") from None


def embed(texts, embedder="gemini"):
    """One 768-d vector per text, in order. Callers add the embedder's doc/query prefix themselves."""
    alias = EMBEDDERS[embedder]["alias"]
    vectors = []
    for start in range(0, len(texts), BATCH):
        batch = texts[start:start + BATCH]
        data = _post("/embeddings", {"model": alias, "input": batch})["data"]
        if len(data) != len(batch):
            raise GatewayError(f"got {len(data)} vectors for {len(batch)} texts")
        vectors.extend(d["embedding"] for d in data)
    return vectors


def chat(prompt, model="gemini", temperature=None):
    """Returns (answer_text, model_that_actually_answered) - the second shows gateway fallbacks."""
    body = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if temperature is not None:
        body["temperature"] = temperature
    r = _post("/chat/completions", body)
    return (r["choices"][0]["message"]["content"] or "").strip(), r.get("model", model)
