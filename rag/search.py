"""
Query the pgvector table with semantic search.

Usage:
  python rag/search.py "How do I activate UPI?"
  python rag/search.py "What warranty comes with the Bolt Sedan?" --corpus "Aventro Motors" -k 3
"""

import argparse
import os

import psycopg
from google import genai
from google.genai import types
from pgvector.psycopg import register_vector

MODEL, DIM = "gemini-embedding-2", 768

ap = argparse.ArgumentParser()
ap.add_argument("query")
ap.add_argument("--corpus")
ap.add_argument("-k", type=int, default=5)
args = ap.parse_args()

client = genai.Client()
qvec = client.models.embed_content(
    model=MODEL, contents=args.query,
    config=types.EmbedContentConfig(task_type="RETRIEVAL_QUERY", output_dimensionality=DIM),
).embeddings[0].values

with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
    register_vector(conn)
    sql = """SELECT corpus, doc_name, heading, content, 1 - (embedding <=> %(q)s::vector) AS score
             FROM chunks {where} ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s"""
    where = "WHERE corpus = %(corpus)s" if args.corpus else ""
    rows = conn.execute(sql.format(where=where), {"q": qvec, "k": args.k, "corpus": args.corpus}).fetchall()

for corpus, doc, heading, content, score in rows:
    print(f"\n[{score:.3f}] {corpus} / {doc}  —  {heading}")
    print("   " + content[:300].replace("\n", "\n   ") + ("..." if len(content) > 300 else ""))
