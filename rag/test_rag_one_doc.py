"""
End-to-end RAG test on ONE document, with every model call going through the LiteLLM gateway:
  chunk -> embed (gateway: gemini-embedding) -> store in pgvector -> retrieve -> answer (gateway: gemini) -> check.

Uses its own table (rag_test_chunks), so the main `chunks` index is untouched.

Env var: DATABASE_URL (postgresql://postgres:<password>@localhost:5432/app)
Needs the gateway running (learningllm/start_provider_gateway.sh); no API key is needed here.

Usage:
  python rag/test_rag_one_doc.py
  python rag/test_rag_one_doc.py --model auto
  python rag/test_rag_one_doc.py --doc "datasets/ZX Bank/md/<file>.md" --ask "your question"
"""

import argparse
import os
import sys
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway_llm import GatewayError, chat, embed
from chunking import DATASETS, DIM, chunk_document  # reuse the real chunker

TABLE = "rag_test_chunks"
DEFAULT_DOC = DATASETS / "Aventro Motors" / "md" / "Aventro Bolt Sedan.md"

# (question, substrings any of which must appear in the answer) for the default document.
# The last one is NOT in the document: a grounded RAG answer should say it doesn't know.
CHECKS = [
    ("What is the ex-showroom price of the Electric ZX Bolt Sedan?", ["16.2"]),
    ("How much boot space does the Bolt Sedan have?", ["470"]),
    ("Which ADAS level does the ZX trim get?", ["level 2"]),
    ("What is the warranty period on the Bolt Sedan?", ["don't know", "do not know", "not mentioned",
                                                        "not provided", "doesn't", "does not", "no information"]),
]

PROMPT = """Answer the question using ONLY the context below.
If the context does not contain the answer, reply exactly: I don't know based on the provided documents.
Keep the answer short.

Context:
{context}

Question: {question}"""


def retrieve(conn, question, k):
    qvec = embed([question])[0]
    return conn.execute(
        f"""SELECT chunk_index, heading, content, 1 - (embedding <=> %(q)s::vector) AS score
            FROM {TABLE} ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s""",
        {"q": qvec, "k": k},
    ).fetchall()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--doc", type=Path, default=DEFAULT_DOC, help="markdown file to ingest")
    ap.add_argument("--ask", action="append", help="your own question (repeatable); skips the built-in checks")
    ap.add_argument("--model", default="gemini", help="gateway chat alias: gemini, gpt or auto")
    ap.add_argument("-k", type=int, default=3, help="chunks to retrieve per question")
    args = ap.parse_args()
    doc_path = args.doc if args.doc.is_absolute() else DATASETS.parent / args.doc
    if not args.ask and doc_path.resolve() != DEFAULT_DOC.resolve():
        sys.exit("Built-in checks are for the Bolt Sedan doc; pass --ask for other documents.")
    db_url = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL")

    # 1. chunk + embed one document (via the gateway)
    doc = doc_path.stem.strip()
    text = doc_path.read_text(encoding="utf-8", errors="replace").replace("\x00", "").strip()
    chunks = chunk_document(text)
    vectors = embed([f"title: {doc} | text: {c}" for _, c in chunks])
    print(f"[ingest] {doc}: {len(chunks)} chunks, {len(vectors[0])}-dim vectors (via gateway)")

    with psycopg.connect(db_url, autocommit=True) as conn:
        # 2. store in a throwaway table (rebuilt every run)
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(conn)
        conn.execute(f"DROP TABLE IF EXISTS {TABLE}")
        conn.execute(f"""CREATE TABLE {TABLE} (chunk_index int PRIMARY KEY, heading text,
                         content text NOT NULL, embedding vector({DIM}) NOT NULL)""")
        conn.cursor().executemany(f"INSERT INTO {TABLE} VALUES (%s,%s,%s,%s)",
                                  [(i, h, c, v) for i, ((h, c), v) in enumerate(zip(chunks, vectors))])
        print(f"[store]  {conn.execute(f'SELECT count(*) FROM {TABLE}').fetchone()[0]} rows in {TABLE}")

        # 3. retrieve + 4. generate via the gateway (+ check)
        checks = [(q, None) for q in args.ask] if args.ask else CHECKS
        failed = 0
        for question, expect in checks:
            hits = retrieve(conn, question, args.k)
            context = "\n\n---\n\n".join(content for _, _, content, _ in hits)
            reply, used = chat(PROMPT.format(context=context, question=question), args.model)
            ok = expect is None or any(e in reply.lower() for e in expect)
            failed += not ok
            status = "" if expect is None else ("PASS " if ok else "FAIL ")
            print(f"\n{status}Q: {question}")
            print("   retrieved: " + ", ".join(f"#{i} {(h or '').split(' > ')[-1]} ({s:.2f})" for i, h, _, s in hits))
            print(f"   A ({used}): {reply}")

    if not args.ask:
        print(f"\n{len(checks) - failed}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GatewayError as e:
        sys.exit(str(e))
