"""
Automated RAG eval: run each question in an eval file through the real pipeline (ask.answer) and grade it.

A case passes when the answer contains every `must_include` group (any one alternative per group, case-insensitive).
The run passes when at least `min_pass` cases pass (default from the eval file, e.g. 4 of 5). Exit code 0 = pass.

Usage:
  python rag/eval_rag.py                                   # rag/evals/cloudway.json, local embeddings + gemini answers
  python rag/eval_rag.py --ingest                          # first make sure the eval's corpus is embedded (CI does this)
  python rag/eval_rag.py --model local-chat --min-pass 3   # try another answering model
  python rag/eval_rag.py --report eval-report.json

Needs the gateway running and DATABASE_URL. In GitHub Actions it also writes a table to the job summary.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ask import answer
from gateway_llm import EMBEDDERS, GatewayError

DEFAULT_EVAL = Path(__file__).resolve().parent / "evals" / "cloudway.json"


def normalize(text):
    # Models write curly quotes and dashes; fold them so "don’t" matches "don't".
    return (text.lower().replace("’", "'").replace("‘", "'")
            .replace("–", "-").replace("—", "-").replace(" ", " "))


def grade(reply, groups):
    """Returns the list of groups that did NOT match (empty list = pass)."""
    r = normalize(reply)
    return [g for g in groups if not any(normalize(alt) in r for alt in g)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", type=Path, default=DEFAULT_EVAL, help="eval JSON file")
    ap.add_argument("--embedder", choices=EMBEDDERS, default="local")
    ap.add_argument("--model", default="gemini", help="gateway chat alias that answers")
    ap.add_argument("-k", type=int, default=4, help="chunks per question")
    ap.add_argument("--min-pass", type=int, help="override the eval file's min_pass")
    ap.add_argument("--ingest", action="store_true", help="embed the eval corpus first if needed (local embedder only)")
    ap.add_argument("--report", type=Path, help="write a JSON report here")
    args = ap.parse_args()

    spec = json.loads(args.eval.read_text(encoding="utf-8"))
    cases, corpus = spec["cases"], spec.get("corpus")
    min_pass = args.min_pass if args.min_pass is not None else spec.get("min_pass", len(cases))
    db_url = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL")

    if args.ingest:
        if args.embedder != "local":
            sys.exit("--ingest only supports --embedder local (Gemini ingest uses rag/ingest.py and the daily quota).")
        from ingest_local import ingest
        counts = ingest(db_url, corpus, log=lambda m: print(f"[ingest] {m}", flush=True))
        print(f"[ingest] {corpus}: {counts.get(corpus, 0)} chunks in {EMBEDDERS['local']['table']}", flush=True)

    print(f"\n{spec.get('name', args.eval.name)}: {len(cases)} cases, corpus={corpus}, "
          f"embedder={args.embedder}, model={args.model}, need {min_pass} to pass\n", flush=True)
    results = []
    for c in cases:
        t0 = time.time()
        try:
            reply, used, hits = answer(db_url, c["question"], corpus, args.embedder, args.model, args.k, temperature=0)
            error = None
        except GatewayError as e:
            reply, used, hits, error = "", None, [], str(e)
        missing = grade(reply, c["must_include"]) if not error else c["must_include"]
        docs = [h[1] for h in hits]
        retrieved = (not c.get("expect_docs")) or any(d in docs for d in c["expect_docs"])
        r = dict(id=c["id"], type=c.get("type"), question=c["question"], passed=not missing and not error,
                 answer=reply, answered_by=used, missing=missing, error=error,
                 retrieved_expected_doc=retrieved, top_docs=docs, seconds=round(time.time() - t0, 1))
        results.append(r)
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"{mark}  {c['id']:24s} retrieval={'ok' if retrieved else 'MISS'}  ({r['seconds']}s, {used})")
        print(f"      Q: {c['question']}")
        print(f"      A: {(reply or error).strip()[:300].replace(chr(10), ' ')}")
        if missing and not error:
            print(f"      missing: {missing}")
        print(flush=True)

    passed = sum(r["passed"] for r in results)
    ok = passed >= min_pass
    print(f"{passed}/{len(results)} passed (need {min_pass}) -> {'PASS' if ok else 'FAIL'}")

    if args.report:
        args.report.write_text(json.dumps(dict(eval=spec.get("name"), embedder=args.embedder, model=args.model,
                                               passed=passed, total=len(results), min_pass=min_pass, ok=ok,
                                               results=results), indent=2), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        lines = [f"## {spec.get('name')}: {passed}/{len(results)} passed (need {min_pass}) {'✅' if ok else '❌'}",
                 f"embedder `{args.embedder}`, model `{args.model}`", "",
                 "| | Case | Retrieval | Answer |", "|---|---|---|---|"]
        for r in results:
            ans = (r["answer"] or r["error"] or "").replace("\n", " ").replace("|", "\\|")[:160]
            lines.append(f"| {'✅' if r['passed'] else '❌'} | {r['id']} | {'ok' if r['retrieved_expected_doc'] else 'miss'} | {ans} |")
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
