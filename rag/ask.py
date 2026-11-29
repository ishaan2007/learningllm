"""
Ask a question over the full pgvector index (built by ingest.py); model calls go through the LiteLLM gateway.

  question -> embed (gateway: gemini-embedding) -> top-k chunks from `chunks` -> answer (gateway chat alias)

Env var: DATABASE_URL. Needs the gateway running (learningllm/start_provider_gateway.sh).

Usage:
  python rag/ask.py "How do I activate UPI?"
  python rag/ask.py "What does the Bolt Sedan ZX cost?" --corpus "Aventro Motors" --model auto -k 5
"""

import argparse
import os
import sys
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway_llm import EMBEDDERS, GatewayError, chat, embed

PROMPT = """Answer the question using ONLY the numbered sources below. Cite sources like [1].
If the sources do not contain the answer, reply exactly: I don't know based on the provided documents.

Sources:
{sources}

Question: {question}"""


def retrieve(db_url, question, corpus=None, embedder="gemini", k=5):
    """Top-k chunks as (corpus, doc_name, heading, content, score), best first."""
    e = EMBEDDERS[embedder]
    qvec = embed([e["query_prefix"] + question], embedder)[0]
    with psycopg.connect(db_url) as conn:
        register_vector(conn)
        where = "WHERE corpus = %(corpus)s" if corpus else ""
        return conn.execute(
            f"""SELECT corpus, doc_name, heading, content, 1 - (embedding <=> %(q)s::vector) AS score
                FROM {e['table']} {where} ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s""",
            {"q": qvec, "k": k, "corpus": corpus},
        ).fetchall()


def answer(db_url, question, corpus=None, embedder="gemini", model="gemini", k=5, temperature=None):
    """Full RAG: returns (reply, model_that_answered, hits). Used by the CLI below and by eval_rag.py."""
    hits = retrieve(db_url, question, corpus, embedder, k)
    if not hits:
        raise SystemExit("No chunks found. Run rag/ingest.py / rag/ingest_local.py first (or check --corpus).")
    sources = "\n\n".join(f"[{n}] ({doc}) {content}" for n, (_, doc, _, content, _) in enumerate(hits, 1))
    reply, used = chat(PROMPT.format(sources=sources, question=question), model, temperature)
    return reply, used, hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--corpus", help="limit to one dataset folder, e.g. 'ZX Bank'")
    ap.add_argument("--model", default="gemini", help="gateway chat alias: gemini, gpt, auto or local-chat")
    ap.add_argument("--embedder", choices=EMBEDDERS, default="gemini",
                    help="gemini (table chunks) or local (Ollama nomic-embed-text, table chunks_local)")
    ap.add_argument("-k", type=int, default=5)
    args = ap.parse_args()
    db_url = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL")

    reply, used, hits = answer(db_url, args.question, args.corpus, args.embedder, args.model, args.k)
    print(f"{reply}\n\n(answered by {used})")
    for n, (corpus, doc, heading, _, score) in enumerate(hits, 1):
        print(f"  [{n}] {score:.2f}  {corpus} / {doc}" + (f"  -  {heading.split(' > ')[-1]}" if heading else ""))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GatewayError as e:
        sys.exit(str(e))
