# RAG: Markdown → chunks → embeddings → pgvector → answers via the LiteLLM gateway

Documents come from https://github.com/udayallu/RAG-Multi-Corpus, cloned next to this repo
(or set `RAG_DATASETS` to its `datasets/` folder). Run everything from the repo root with `.venv\Scripts\python`.
See `../CLAUDE.md` for the full picture, including the evals (`rag/eval_rag.py`) and CI.

## Setup

```powershell
pip install google-genai "psycopg[binary]" pgvector
$env:GEMINI_API_KEY = "..."
$env:DATABASE_URL  = "postgresql://postgres:<password>@localhost:5432/app"
```

## Run

```powershell
python rag/ingest.py --reset          # build the index from $RAG_DATASETS/*/md
python rag/search.py "How do I activate UPI?" -k 3
python rag/search.py "Bolt Sedan mileage" --corpus "Aventro Motors"
```

## Ask questions through the LLM gateway

`ask.py` and `test_rag_one_doc.py` send every model call to the LiteLLM gateway in this repo
(`provider_gateway.yaml`), via `gateway_llm.py`. They need no API key,
because the gateway holds it. Start the gateway first (PowerShell, repo root):

```powershell
powershell -ExecutionPolicy Bypass -File .\start_provider_gateway.ps1
```

Then, with only `DATABASE_URL` set:

```powershell
python rag/ask.py "How do I activate UPI?" --corpus "ZX Bank"
python rag/ask.py "Bolt Sedan ZX price?" --model auto     # gateway alias: gemini | gpt | auto
python rag/test_rag_one_doc.py                            # 4 pass/fail checks on one document
```

- Embeddings use the gateway alias `gemini-embedding` (gemini-embedding-2, 768d). Its vectors are
  identical to the ones `ingest.py` stores, so the existing index works without re-ingesting.
- Answers use the chat alias you pick, and the output shows which model actually answered,
  so you can see gateway fallbacks.
- Set `LLM_GATEWAY_URL` if the gateway isn't on `http://127.0.0.1:4000/v1`.
- `ingest.py` and `search.py` still call Gemini directly.

### Free local embeddings (no daily quota)

`ingest_local.py` embeds the same chunks with `nomic-embed-text`, which runs in the Ollama Docker container
and is served through the gateway alias `local-embedding`, into a separate table, `chunks_local`.
The two models' vectors can't be compared, so each model gets its own table.

```bash
docker run -d --name ollama -p 127.0.0.1:11434:11434 -v ollama:/root/.ollama --restart unless-stopped ollama/ollama:0.12.6
docker exec ollama ollama pull nomic-embed-text
python rag/ingest_local.py                     # ~11 min on CPU for all 942 chunks
python rag/ask.py "What awards did ZX Bank Ltd. win in 2023?" --corpus "ZX Bank" --embedder local
```

## What each step does

1. **Load**: reads the `.md` copy of every document. The other formats (pdf, docx…) hold the same content, and Markdown is the cleanest to parse.
2. **Chunk**: splits on `#`/`##`/`###` headings, merges small sections, and splits large ones on paragraph boundaries with ~60 tokens of overlap. Target size is ~400 tokens. Tokens are estimated as `chars / 4`.
3. **Embed**: `gemini-embedding-2` with `output_dimensionality=768`.
   - Documents use `task_type=RETRIEVAL_DOCUMENT` and queries use `RETRIEVAL_QUERY`, so the vectors are tuned for search.
   - Each chunk is embedded as `title: <doc> | text: <chunk>`, so the vector also carries which document the chunk came from.
   - Gotcha: gemini-embedding-2 is multimodal. Passing a *list of strings* returns **one** combined vector. Wrap each text in its own `types.Content` to get one vector per chunk.
4. **Store**: table `chunks(corpus, doc_name, chunk_index, heading, content, token_count, embedding vector(768))` with an HNSW cosine index. Search uses `ORDER BY embedding <=> query_vec`, where `<=>` is cosine distance.

## Tuning ideas to try

- `CHUNK_TOKENS` / `OVERLAP_TOKENS` in `ingest.py`, then measure with `python rag/eval_rag.py` (add cases from the dataset's `Dataset categories - queries_01122025.csv`).
- Ingest the PDF/DOCX versions instead and compare retrieval quality (cross-format robustness).
- Hybrid search: add a `tsvector` column and combine it with vector scores.
