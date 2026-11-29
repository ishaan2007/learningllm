"""
Shared chunking + dataset location (no API dependencies, so CI can use it without google-genai).

The dataset is the public RAG-Multi-Corpus repo (https://github.com/udayallu/RAG-Multi-Corpus).
Point RAG_DATASETS at its `datasets/` folder; by default we use a sibling checkout:
  <projects>/RAG-Multi-Corpus/datasets
"""

import os
import re
from pathlib import Path

DIM = 768               # vector size used by every embedder here
CHUNK_TOKENS = 400      # target size of a chunk
OVERLAP_TOKENS = 60     # tokens repeated between consecutive chunks of a long section

REPO = Path(__file__).resolve().parent.parent
DATASETS = Path(os.environ.get("RAG_DATASETS", REPO.parent / "RAG-Multi-Corpus" / "datasets")).resolve()


def corpus_documents(corpus=None):
    """Yield (corpus_name, doc_name, markdown_text) for every non-empty .md file."""
    if not DATASETS.is_dir():
        raise SystemExit(f"Dataset folder not found: {DATASETS}\n"
                         "Clone https://github.com/udayallu/RAG-Multi-Corpus next to this repo or set RAG_DATASETS.")
    for corpus_dir in sorted(p for p in DATASETS.iterdir() if p.is_dir()):
        if corpus and corpus_dir.name != corpus:
            continue
        for f in sorted((corpus_dir / "md").glob("*")):
            if not f.is_file():
                continue
            # Postgres text can't hold NUL bytes, and some source files contain them
            text = f.read_text(encoding="utf-8", errors="replace").replace(chr(0), "").strip()
            if text:
                yield corpus_dir.name, f.stem.strip(), text


# ---------------------------------------------------------------- tokenizing / chunking

def approx_tokens(text: str) -> int:
    """Cheap token estimate (~4 chars per token for English). Exact counts come from Gemini later."""
    return max(1, len(text) // 4)


def split_sections(md: str):
    """Split markdown into (heading_path, body) pairs at #, ##, ### headings."""
    sections, path, buf = [], [], []
    for line in md.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)", line)
        if m:
            if "".join(buf).strip():
                sections.append((" > ".join(path), "\n".join(buf).strip()))
            level, title = len(m.group(1)), m.group(2).strip()
            path = path[: level - 1] + [title]
            buf = [line]
        else:
            buf.append(line)
    if "".join(buf).strip():
        sections.append((" > ".join(path), "\n".join(buf).strip()))
    return sections


def split_long(text: str):
    """Split an oversized section on paragraph/line boundaries with overlap."""
    units = [u for u in re.split(r"\n\s*\n|\n(?=[-*\d])", text) if u.strip()]
    chunks, cur = [], []
    for u in units:
        if cur and approx_tokens("\n".join(cur + [u])) > CHUNK_TOKENS:
            chunks.append("\n".join(cur))
            # carry the tail of the previous chunk forward as overlap
            tail, n = [], 0
            for prev in reversed(cur):
                n += approx_tokens(prev)
                if n > OVERLAP_TOKENS:
                    break
                tail.insert(0, prev)
            cur = tail
        cur.append(u)
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def chunk_document(md: str):
    """Merge small sections together, split big ones. Returns list of (heading, text)."""
    out, cur_head, cur = [], None, []
    for heading, body in split_sections(md):
        if approx_tokens(body) > CHUNK_TOKENS:
            if cur:
                out.append((cur_head, "\n\n".join(cur)))
                cur_head, cur = None, []
            out.extend((heading, piece) for piece in split_long(body))
            continue
        if cur and approx_tokens("\n\n".join(cur + [body])) > CHUNK_TOKENS:
            out.append((cur_head, "\n\n".join(cur)))
            cur_head, cur = None, []
        cur_head = cur_head or heading
        cur.append(body)
    if cur:
        out.append((cur_head, "\n\n".join(cur)))
    return out
