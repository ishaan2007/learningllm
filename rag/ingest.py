"""
Ingest the RAG-Multi-Corpus markdown files into pgvector.

Pipeline:  load .md  ->  chunk (heading-aware, token-budgeted)  ->  embed (gemini-embedding-2, 768d)  ->  upsert into Postgres

Env vars:
  GEMINI_API_KEY   Google AI Studio key
  DATABASE_URL     e.g. postgresql://postgres:<password>@localhost:5432/app

Usage:
  python rag/ingest.py                 # all corpora
  python rag/ingest.py --reset         # drop & recreate the table first
  python rag/ingest.py --corpus "ZX Bank"

Documents come from RAG_DATASETS (see chunking.py).
"""

import argparse
import os
import re
import sys
import time
from pathlib import Path

import psycopg
from google import genai
from google.genai import types
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chunking import DATASETS, DIM, approx_tokens, chunk_document, corpus_documents

MODEL = "gemini-embedding-2"
BATCH = 50              # texts per embedding request



# ---------------------------------------------------------------- database

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    id           bigserial PRIMARY KEY,
    corpus       text    NOT NULL,
    doc_name     text    NOT NULL,
    chunk_index  int     NOT NULL,
    heading      text,
    content      text    NOT NULL,
    token_count  int,
    embedding    vector({DIM}) NOT NULL,
    UNIQUE (corpus, doc_name, chunk_index)
);
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw
    ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_corpus_idx ON chunks (corpus);
"""


class TokenBudget:
    """Keeps us under the per-minute token quota (free tier: 30k tokens/min for gemini-embedding-2)."""

    def __init__(self, per_minute):
        self.per_minute, self.log = per_minute, []

    def wait_for(self, tokens):
        while True:
            now = time.time()
            self.log = [(t, n) for t, n in self.log if now - t < 60]
            if sum(n for _, n in self.log) + tokens <= self.per_minute:
                self.log.append((now, tokens))
                return
            time.sleep(60 - (now - self.log[0][0]) + 0.5)


def embed(client, texts):
    # IMPORTANT: gemini-embedding-2 is multimodal - a plain list of strings is treated as
    # ONE input made of several parts and returns ONE vector. Wrap each text in its own
    # Content so we get one embedding per chunk.
    contents = [types.Content(parts=[types.Part(text=t)]) for t in texts]
    for attempt in range(8):
        try:
            r = client.models.embed_content(
                model=MODEL,
                contents=contents,
                config=types.EmbedContentConfig(task_type="RETRIEVAL_DOCUMENT", output_dimensionality=DIM),
            )
            vectors = [e.values for e in r.embeddings]
            assert len(vectors) == len(texts), f"got {len(vectors)} vectors for {len(texts)} texts"
            return vectors
        except Exception as e:  # rate limits etc.
            if "PerDay" in str(e):
                sys.exit("Daily embedding quota exhausted (free tier: 1000 requests/day; each chunk = 1 request).\n"
                         "Re-run tomorrow - already-stored chunks are skipped.")
            m = re.search(r"retry in ([\d.]+)s", str(e))
            wait = float(m.group(1)) + 1 if m else 2 ** attempt * 5
            print(f"  embed error ({e.__class__.__name__}), retrying in {wait:.0f}s")
            time.sleep(wait)
    raise RuntimeError("embedding failed repeatedly")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", help="only ingest this dataset folder")
    ap.add_argument("--reset", action="store_true", help="drop the chunks table first")
    args = ap.parse_args()

    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        sys.exit("Set DATABASE_URL, e.g. postgresql://postgres:<password>@localhost:5432/app")
    client = genai.Client()  # reads GEMINI_API_KEY

    # 1. load + chunk
    rows = []
    for corpus, doc, text in corpus_documents(args.corpus):
        for i, (heading, content) in enumerate(chunk_document(text)):
            # prepend doc title so each chunk carries its context into the embedding
            rows.append(dict(corpus=corpus, doc_name=doc, chunk_index=i,
                             heading=heading, content=content,
                             embed_text=f"title: {doc} | text: {content}"))
    print(f"{len(rows)} chunks prepared")

    with psycopg.connect(db_url, autocommit=True) as conn:
        if args.reset:
            conn.execute("DROP TABLE IF EXISTS chunks")
        conn.execute(SCHEMA)
        register_vector(conn)

        # resume support: skip chunks already stored (use --reset to rebuild everything)
        done = set(conn.execute("SELECT corpus, doc_name, chunk_index FROM chunks").fetchall())
        rows = [r for r in rows if (r["corpus"], r["doc_name"], r["chunk_index"]) not in done]
        print(f"{len(done)} chunks already stored, {len(rows)} to embed")

        # 2. embed + 3. upsert, in batches
        budget = TokenBudget(int(os.environ.get("EMBED_TPM", 25000)))
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            texts = [r["embed_text"] for r in batch]
            budget.wait_for(int(sum(approx_tokens(t) for t in texts) * 1.2))  # 20% safety margin
            vectors = embed(client, texts)
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO chunks (corpus, doc_name, chunk_index, heading, content, token_count, embedding)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (corpus, doc_name, chunk_index) DO UPDATE
                       SET heading=EXCLUDED.heading, content=EXCLUDED.content,
                           token_count=EXCLUDED.token_count, embedding=EXCLUDED.embedding""",
                    [(r["corpus"], r["doc_name"], r["chunk_index"], r["heading"], r["content"],
                      approx_tokens(r["content"]), v) for r, v in zip(batch, vectors)],
                )
            print(f"  upserted {min(start + BATCH, len(rows))}/{len(rows)}")

        total = conn.execute("SELECT corpus, count(*) FROM chunks GROUP BY corpus ORDER BY corpus").fetchall()
        for corpus, n in total:
            print(f"{corpus:25s} {n} chunks")


if __name__ == "__main__":
    main()
