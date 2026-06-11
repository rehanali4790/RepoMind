"""JSON serialization for web API responses."""
from __future__ import annotations

from ..index import Chunk
from ..retrieval import ContextBundle, RetrievedItem


def chunk_dict(c: Chunk) -> dict:
    return {
        "id": c.id,
        "file": c.file,
        "language": c.language,
        "kind": c.kind,
        "name": c.name,
        "start_line": c.start_line,
        "end_line": c.end_line,
        "text": c.text,
    }


def item_dict(it: RetrievedItem) -> dict:
    return {
        "chunk": chunk_dict(it.chunk),
        "score": round(it.score, 3),
        "why": it.why,
    }


def bundle_dict(bundle: ContextBundle) -> dict:
    return {
        "query": bundle.query,
        "items": [item_dict(it) for it in bundle.items],
        "trace": bundle.trace,
        "files": bundle.files(),
    }
