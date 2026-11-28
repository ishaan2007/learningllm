"""
Build a second index with the LOCAL embedding model (nomic-embed-text in Ollama, via the gateway alias
`local-embedding`). Free, with no quota. Same chunks as ingest.py, stored in table `chunks_local`.

Needs: the `ollama` Docker container, the gateway running, and DATABASE_URL.

Usage:
  python rag/ingest_local.py                    # all corpora, skips chunks already stored
  python rag/ingest_local.py --reset            # rebuild the table
  python rag/ingest_local.py --corpus "ZX Bank"
"""

import argparse
import os
import sys
import time
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chunking import DIM, approx_tokens, chunk_document, corpus_documents
from gateway_llm import EMBEDDERS, GatewayError, embed

E = EMBEDDERS["local"]
TABLE = E["table"]
BATCH = 32

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS {TABLE} (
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
CREATE INDEX IF NOT EXISTS {TABLE}_embedding_hnsw ON {TABLE} USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS {TABLE}_corpus_idx ON {TABLE} (corpus);
"""


def ingest(db_url, corpus=None, reset=False, log=print):
    """Embed every chunk of `corpus` (or all corpora) that isn't stored yet. Returns chunks per corpus."""
    rows = []
    for corp, doc, text in corpus_documents(corpus):
        for i, (heading, content) in enumerate(chunk_document(text)):
            rows.append((corp, doc, i, heading, content, f"{E['doc_prefix']}title: {doc} | text: {content}"))
    log(f"{len(rows)} chunks prepared")

    with psycopg.connect(db_url, autocommit=True) as conn:
        if reset:
            conn.execute(f"DROP TABLE IF EXISTS {TABLE}")
        conn.execute(SCHEMA)
        register_vector(conn)
        done = set(conn.execute(f"SELECT corpus, doc_name, chunk_index FROM {TABLE}").fetchall())
        rows = [r for r in rows if r[:3] not in done]
        log(f"{len(done)} already stored, {len(rows)} to embed")

        t0 = time.time()
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            vectors = embed([r[5] for r in batch], "local")
            conn.cursor().executemany(
                f"""INSERT INTO {TABLE} (corpus, doc_name, chunk_index, heading, content, token_count, embedding)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (corpus, doc_name, chunk_index) DO UPDATE
                    SET heading=EXCLUDED.heading, content=EXCLUDED.content, embedding=EXCLUDED.embedding""",
                [(c, d, i, h, txt, approx_tokens(txt), v) for (c, d, i, h, txt, _), v in zip(batch, vectors)],
            )
            log(f"  {min(start + BATCH, len(rows))}/{len(rows)}  ({time.time() - t0:.0f}s)")

        return dict(conn.execute(f"SELECT corpus, count(*) FROM {TABLE} GROUP BY 1 ORDER BY 1").fetchall())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus")
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    db_url = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL")
    for corpus, n in ingest(db_url, args.corpus, args.reset).items():
        print(f"{corpus:25s} {n} chunks")


if __name__ == "__main__":
    try:
        main()
    except GatewayError as e:
        sys.exit(str(e))
