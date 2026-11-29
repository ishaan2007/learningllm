# CLAUDE.md

A learning project: a **LiteLLM gateway** that routes to OpenAI, Gemini or local Ollama models, plus a **RAG pipeline**
(`rag/`) that chunks documents, embeds them, stores them in pgvector and answers questions through the gateway.
An automated eval (`rag/eval_rag.py`) runs in GitHub Actions.

The documents come from the public dataset repo https://github.com/udayallu/RAG-Multi-Corpus, cloned next to this one
(`../RAG-Multi-Corpus`). It is someone else's repo: don't commit to it. Set `RAG_DATASETS` to
use another copy of its `datasets/` folder.

## Layout

- `provider_gateway.yaml`: gateway aliases (table below). `start_provider_gateway.ps1` (PowerShell) and `.sh` (bash/CI) start it.
- `test_gateway.py`, `test_provider_gateway.py`, `test_litellm.py`, `gateway.yaml`: earlier gateway examples.
- `rag/chunking.py`: dataset location + heading-aware chunks (~400 tokens, 60 overlap). No API dependencies.
- `rag/gateway_llm.py`: `embed(texts, embedder)` and `chat(prompt, model)` against the gateway, plus `EMBEDDERS`. Standard library only.
- `rag/ask.py`: full RAG answer with [n] citations. `retrieve()` / `answer()` are importable.
- `rag/ingest_local.py`: embed chunks with the local model → `chunks_local`. `ingest()` is importable.
- `rag/ingest.py`, `rag/search.py`: older scripts that call Gemini **directly** (need `GEMINI_API_KEY`) → `chunks`.
- `rag/embed_query.py`: embed any question for manual SQL (`--sql` prints a ready-to-run query).
- `rag/eval_rag.py` + `rag/evals/cloudway.json`: automated eval (see below).
- `rag/test_rag_one_doc.py`: older one-document check that uses Gemini embeddings (and so the daily quota).
- `.github/workflows/rag-eval.yml`: runs the eval in CI.

## Environment (Windows)

- The user's terminal is **PowerShell**. Don't give them bash syntax such as `VAR=value cmd`.
- Python: use `.venv\Scripts\python` (3.13), which has LiteLLM and the RAG dependencies (`requirements.txt` + `rag/requirements.txt`).
  The global `python` is 3.15, which LiteLLM won't install on. Set `PYTHONUTF8=1` so non-ASCII text (₹, –) prints.
- Docker containers: `pgvector` (pg17, vector 0.8.7, `localhost:5432`, database `app`, user `postgres`) and
  `ollama` (`ollama/ollama:0.12.6`, `127.0.0.1:11434`, models `nomic-embed-text` and `qwen2.5:3b`; restarts with Docker).
- Build `DATABASE_URL` from the container's password without printing it (Git Bash):
  ```bash
  PGPASS="$(docker inspect pgvector --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^POSTGRES_PASSWORD=//p' | tr -d '\r\n')"
  export DATABASE_URL="postgresql://postgres:$(python -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$PGPASS")@localhost:5432/app"; unset PGPASS
  ```
- API keys are saved as Windows **user** environment variables (`GEMINI_API_KEY`, `OPENAI_API_KEY`). Never print, log or commit them.
  `start_provider_gateway.ps1` reads them itself, even in a terminal opened before they were saved.

## The gateway

LiteLLM proxy on `http://127.0.0.1:4000/v1` (override with `LLM_GATEWAY_URL`). Start it in PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File .\start_provider_gateway.ps1
```

| Alias              | Kind      | Model                                                            |
|--------------------|-----------|------------------------------------------------------------------|
| `gemini-embedding` | embedding | `gemini/gemini-embedding-2`, 768d                                |
| `local-embedding`  | embedding | `ollama/nomic-embed-text`, 768d, free, CPU only                  |
| `gemini`           | chat      | `gemini/gemini-3.1-flash-lite` (falls back to `gpt`)             |
| `gpt`              | chat      | `openai/gpt-5-mini` (falls back to `gemini`)                     |
| `auto`             | chat      | OpenAI first, then Gemini                                        |
| `local-chat`       | chat      | `ollama_chat/qwen2.5:3b`, CPU, ~35-55 s per answer, no fallback  |

## Two embedding indexes

| `--embedder` | Gateway alias      | Table          | Text prefixes                          |
|--------------|--------------------|----------------|----------------------------------------|
| `gemini`     | `gemini-embedding` | `chunks`       | none                                   |
| `local`      | `local-embedding`  | `chunks_local` | `search_document: ` / `search_query: ` |

- Both are 768d, but they're **different vector spaces**: only search a model's own table with that model's query vectors.
- nomic-embed-text needs its prefixes. Leaving them out quietly makes retrieval worse.
- `chunks_local` has all 942 chunks (about 11 min on CPU to rebuild). `chunks` has 905: ZX Bank is 37 short because the
  Gemini ingest hit the daily quota.

## Asking questions

Path: **question → embed (gateway) → nearest chunks in pgvector → prompt → chat model (gateway) → answer + sources**.
```bash
.venv/Scripts/python rag/ask.py "How do I activate UPI?" --corpus "ZX Bank" --embedder local
.venv/Scripts/python rag/ask.py "..." --embedder local --model local-chat      # fully local, nothing leaves the machine
.venv/Scripts/python rag/embed_query.py "..." --sql --corpus "ZX Bank" > query.sql   # then: docker exec -i pgvector psql -U postgres -d app < query.sql
```
The prompt says to answer only from the sources and otherwise reply exactly `I don't know based on the provided documents.`
Keep that rule when changing prompts, because the dataset and the eval are designed to catch made-up answers.

## Evals

```bash
.venv/Scripts/python rag/eval_rag.py              # 5 CloudWay-24 cases, local embeddings + gemini answers, passes at >= 4/5
.venv/Scripts/python rag/eval_rag.py --ingest     # embed the eval corpus first if needed (what CI does)
.venv/Scripts/python rag/eval_rag.py --model local-chat --min-pass 3 --report eval-report.json
```
- A case passes when the answer contains every `must_include` group (any one alternative per group, case-insensitive;
  curly quotes are normalized). `expect_docs` is reported as a retrieval check only.
- One case (`unanswerable-ceo`) must answer "I don't know": it catches made-up answers.
- Add cases to `rag/evals/*.json`, using questions and facts from the dataset's
  `datasets/Dataset categories - queries_01122025.csv`. Check each expected fact really is in the `.md` file.
- Answers use `temperature=0`. Exit code 0 means the run passed. Last local run: 5/5 in 80 s on a fresh database.

## CI (`.github/workflows/rag-eval.yml`)

Runs on PRs and pushes to `main` that touch `rag/`, the gateway config or requirements, and also on demand.
It uses service containers `pgvector/pgvector:pg17` and `ollama/ollama:0.12.6`, a sparse checkout of the dataset repo
(CloudWay-24 Markdown only, pinned commit `39071af`), starts the gateway with `start_provider_gateway.sh`, then runs
`eval_rag.py --ingest`. The results go to the job summary and an `eval-report.json` artifact.
It needs **`GEMINI_API_KEY` as a secret of the `LLMTests` environment** (the job declares `environment: LLMTests`). Pull requests from forks don't get secrets, so they fail at the first step.

## Gotchas

- **Gemini free tier allows 1,000 embedding requests per day**, and each text counts as one. A 429 with
  `EmbedContentRequestsPerDayPerProjectPerModel-FreeTier` means the daily limit is used up. Answer generation has a separate quota.
  That's why the eval and CI use local embeddings.
- The OpenAI account currently has no credits, so `gpt` and `auto` fall back to Gemini.
- Windows PowerShell 5.1: native programs' stderr plus `$ErrorActionPreference='Stop'` kills the script. That's why the
  `.ps1` script sets `Continue` before starting the server.
- With the `google-genai` SDK directly, pass each text to `gemini-embedding-2` as its own `types.Content`. A plain list of
  strings returns ONE combined vector. The gateway already sends one request per text.
- **LiteLLM treats `DATABASE_URL` as its own database** (keys and spend tracking via Prisma), and crashes at startup with
  `No module named 'prisma'` if that variable is set. The RAG scripts use the same name for pgvector, so both start
  scripts hide it from the gateway process. Never pass `DATABASE_URL` to the gateway.
- The gateway has no auth and must stay on loopback.
