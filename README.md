# learningllm

Try a small Gemini request through LiteLLM:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python test_litellm.py --mock
```

Create your own Gemini API key at https://aistudio.google.com/apikey
(model access and available quota are required). Never commit it or paste it into chat.
In this cloud environment, add the `LITELLM_API_KEY` secret in environment
settings with destination `generativelanguage.googleapis.com`. The program also accepts
`GEMINI_API_KEY` when running locally.

For a local terminal, enter the key without displaying it or saving it in shell history:

```bash
read -rsp 'Gemini API key: ' LITELLM_API_KEY
export LITELLM_API_KEY
echo
.venv/bin/python test_litellm.py
```

Use `--prompt 'Explain LiteLLM in one sentence'` or `--model gemini/gemini-3.1-flash-lite`
to customize the request. A live request uses your API credits. `--mock` runs
without credentials or an API request and does not verify Gemini connectivity.
Use `--timeout 60` to set the request timeout in seconds.

The prepared cloud Python environment is `/workspace/.venvs/learningllm`;
use its `bin/python` in place of `.venv/bin/python` there.

## Run LiteLLM as a gateway

The request path is: Python client → local LiteLLM gateway → Gemini.
The gateway exposes an OpenAI-compatible API and maps the `gemini-learning`
alias to `gemini/gemini-3.1-flash-lite` in `gateway.yaml`. The client needs
only the alias; the Gemini key stays in the gateway.

Install the dependencies above, then start the gateway in one terminal:

```bash
PYTHON=.venv/bin/python bash start_gateway.sh
```

In the cloud environment, use:

```bash
PYTHON=/workspace/.venvs/learningllm/bin/python bash start_gateway.sh
```

From a second terminal in this repository, check readiness, list aliases,
and make a live request (uses your Gemini quota):

```bash
curl --fail http://127.0.0.1:4000/health/liveliness
curl --fail http://127.0.0.1:4000/v1/models
.venv/bin/python test_gateway.py
.venv/bin/python test_gateway.py --prompt 'Explain model routing simply'
```

Use `/workspace/.venvs/learningllm/bin/python` for the client in the cloud.
Stop the foreground gateway with Ctrl+C. Edit `gateway.yaml` and restart
to experiment with aliases or other models available to your Gemini key.
The gateway binds to loopback with no client authentication, for local learning.
Keep it on loopback; shared deployments need authentication and access controls.
No database is needed for this basic routing example.

## Gateway that picks OpenAI or Gemini

`provider_gateway.yaml` defines three aliases behind one OpenAI-compatible endpoint:

| Alias    | Goes to                                             |
|----------|-----------------------------------------------------|
| `gpt`    | OpenAI (`openai/gpt-5-mini`)                        |
| `gemini` | Google (`gemini/gemini-3.1-flash-lite`)              |
| `auto`   | OpenAI first, falls back to Gemini if OpenAI errors |

`gemini` and `gpt` also fall back to each other. Edit the `model:` lines to use other models.
Set one or both keys (silently, as above) and start the gateway:

```bash
read -rsp 'OpenAI API key: ' OPENAI_API_KEY; export OPENAI_API_KEY; echo
read -rsp 'Gemini API key: ' GEMINI_API_KEY; export GEMINI_API_KEY; echo
PYTHON=.venv/bin/python bash start_provider_gateway.sh
```

From a second terminal, choose the provider per request:

```bash
.venv/bin/python test_provider_gateway.py --provider openai
.venv/bin/python test_provider_gateway.py --provider gemini
.venv/bin/python test_provider_gateway.py --provider auto --prompt 'Explain fallbacks simply'
.venv/bin/python test_provider_gateway.py --provider gemini --mock
```

The client prints which underlying model answered, so you can see a fallback happen.
`--mock` makes the gateway return a canned reply without calling a provider.
On Windows, create the venv with `py -3.13 -m venv .venv` and use `.venv/Scripts/python`:
LiteLLM's dependencies don't ship prebuilt packages for Python 3.15 yet.

The gateway also serves embeddings at `POST /v1/embeddings` under the alias
`gemini-embedding` (`gemini/gemini-embedding-2`, 768 dimensions). The RAG scripts in
the RAG-Multi-Corpus project (`rag/ask.py`) use it together with the chat aliases.
On the Gemini free tier, embeddings are limited to 1,000 requests per day, and each text counts as one request.
`local-embedding` (`ollama/nomic-embed-text` at `127.0.0.1:11434`) is a free local alternative with no limit.
It needs the `ollama` Docker container, and its vectors aren't comparable with Gemini's.
`local-chat` (`ollama_chat/qwen2.5:3b`) is a local chat model in the same container. It's free and private,
but runs on the CPU, so expect 30-60 seconds per RAG answer. It has no cloud fallback.

From **PowerShell**, start the gateway with the PowerShell script instead of the bash one. It also reads keys
saved as Windows user variables, so a terminal opened before you saved them still works:

```powershell
powershell -ExecutionPolicy Bypass -File .\start_provider_gateway.ps1
```

If a request reports depleted prepayment credits, add credits to the Gemini
project in Google AI Studio. LiteLLM may wrap that provider billing error
in an HTTP 500 response; the gateway client prints a clearer explanation.

## RAG pipeline and automated evals

`rag/` holds a RAG pipeline over the public [RAG-Multi-Corpus](https://github.com/udayallu/RAG-Multi-Corpus)
dataset (clone it next to this repo, or set `RAG_DATASETS`). Documents are embedded into pgvector, and every model call goes
through this gateway. See [CLAUDE.md](CLAUDE.md) for setup and [rag/README.md](rag/README.md) for the pipeline.

`rag/eval_rag.py` runs 5 CloudWay-24 questions end to end and passes when at least 4 answers contain the expected
facts. One question has no answer in the documents and must get "I don't know":

```bash
.venv/Scripts/python rag/eval_rag.py --ingest
```

GitHub Actions (`.github/workflows/rag-eval.yml`) runs the same eval on pull requests, using pgvector and Ollama
service containers. It reads `GEMINI_API_KEY` from the `LLMTests` environment's secrets.
