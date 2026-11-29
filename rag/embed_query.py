"""
Embed any question (through the gateway) so you can run vector SQL by hand.

  python rag/embed_query.py "Why was ZX Bank recognized for its digital initiatives in 2023?"
      -> writes qvec.txt with the vector as a pgvector literal: [0.0123,-0.0456,...]
  python rag/embed_query.py "..." --sql --corpus "ZX Bank" > query.sql
      -> writes a complete, ready-to-run SELECT with the vector inlined

The query prefix and table are chosen for you from --embedder (default: local), so the vector
always matches the table it will be compared against.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gateway_llm import EMBEDDERS, GatewayError, embed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--embedder", choices=EMBEDDERS, default="local")
    ap.add_argument("--out", default="qvec.txt", help="file for the vector (ignored with --sql)")
    ap.add_argument("--sql", action="store_true", help="print a full SQL query to stdout instead")
    ap.add_argument("--corpus", help="with --sql: add WHERE corpus = '...'")
    ap.add_argument("-k", type=int, default=5, help="with --sql: LIMIT")
    args = ap.parse_args()
    e = EMBEDDERS[args.embedder]

    vec = embed([e["query_prefix"] + args.question], args.embedder)[0]
    literal = "[" + ",".join(f"{x:.7g}" for x in vec) + "]"

    if not args.sql:
        Path(args.out).write_text(literal, encoding="utf-8")
        print(f"wrote {len(vec)}-dim vector to {args.out}  (search table: {e['table']})", file=sys.stderr)
        return 0

    where = "WHERE corpus = '" + args.corpus.replace("'", "''") + "'\n" if args.corpus else ""
    print(f"""-- question: {args.question}
-- embedder: {args.embedder}  (table {e['table']})
WITH q AS (SELECT '{literal}'::vector AS v)
SELECT doc_name,
       heading,
       round((1 - (embedding <=> q.v))::numeric, 3) AS score,
       left(replace(content, E'\\n', ' '), 120) AS preview
FROM {e['table']}, q
{where}ORDER BY embedding <=> q.v
LIMIT {args.k};""")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GatewayError as err:
        sys.exit(str(err))
