"""Symbol-aware chunking + hybrid index with incremental (sha-based) updates.

Default retrieval backend: BM25 (zero-dependency-on-GPU, self-hostable).
Optional: dense embeddings via sentence-transformers if installed and enabled.
"""
from __future__ import annotations

import json
import pickle
import re
from dataclasses import dataclass, asdict
from pathlib import Path

from rank_bm25 import BM25Okapi

from .parser import FileSymbols

MAX_CHUNK_LINES = 120


@dataclass
class Chunk:
    id: str             # file::qualname or file::part-N
    file: str
    language: str
    kind: str
    name: str
    start_line: int
    end_line: int
    text: str
    sha: str            # parent file sha


def _split_long(code: str, start_line: int, max_lines: int = MAX_CHUNK_LINES):
    lines = code.splitlines()
    for i in range(0, len(lines), max_lines):
        yield "\n".join(lines[i:i + max_lines]), start_line + i, start_line + min(i + max_lines, len(lines)) - 1


def chunk_file(fs: FileSymbols, content: str) -> list[Chunk]:
    """Chunk along symbol boundaries; fall back to whole-file blocks."""
    chunks: list[Chunk] = []
    covered: set[int] = set()

    for sym in fs.symbols:
        # skip nested duplicates of huge classes: keep both class header context + methods
        for part, (text, s, e) in enumerate(
            ((t, s, e) for t, s, e in _split_long(sym.code, sym.start_line))
        ):
            cid = f"{fs.file}::{(sym.parent + '.' if sym.parent else '')}{sym.name}"
            if part:
                cid += f"#part{part}"
            chunks.append(
                Chunk(
                    id=cid, file=fs.file, language=fs.language, kind=sym.kind,
                    name=sym.name, start_line=s, end_line=e, text=text, sha=fs.sha,
                )
            )
        covered.update(range(sym.start_line, sym.end_line + 1))

    # module-level remainder (imports, constants, top-level code)
    lines = content.splitlines()
    rem = [(i + 1, l) for i, l in enumerate(lines) if (i + 1) not in covered and l.strip()]
    if rem:
        text = "\n".join(l for _, l in rem[:MAX_CHUNK_LINES])
        chunks.append(
            Chunk(
                id=f"{fs.file}::__module__", file=fs.file, language=fs.language,
                kind="module", name=Path(fs.file).stem,
                start_line=rem[0][0], end_line=rem[min(len(rem), MAX_CHUNK_LINES) - 1][0],
                text=text, sha=fs.sha,
            )
        )
    return chunks


_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")


def _camel_snake_split(tok: str) -> list[str]:
    parts = tok.split("_")
    out: list[str] = []
    for p in parts:
        out.extend(re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+", p) or [p])
    return [o.lower() for o in out if o]


def tokenize(text: str) -> list[str]:
    toks: list[str] = []
    for t in _TOKEN_RE.findall(text):
        toks.append(t.lower())
        toks.extend(_camel_snake_split(t))
    return toks


class HybridIndex:
    """BM25 over symbol-aware chunks, with sha-based incremental updates.

    Optionally adds dense vectors (sentence-transformers) when use_embeddings=True.
    """

    def __init__(self, store_dir: str | Path, use_embeddings: bool = False):
        self.store = Path(store_dir)
        self.store.mkdir(parents=True, exist_ok=True)
        self.chunks: list[Chunk] = []
        self.file_shas: dict[str, str] = {}
        self._bm25: BM25Okapi | None = None
        self._tokens: list[list[str]] = []
        self.use_embeddings = use_embeddings
        self._embedder = None
        self._vectors = None

    # ---------- incremental update ----------

    def changed_files(self, files: dict[str, str]) -> tuple[list[str], list[str]]:
        """files: path->sha. Returns (to_reindex, to_remove)."""
        to_reindex = [p for p, sha in files.items() if self.file_shas.get(p) != sha]
        to_remove = [p for p in self.file_shas if p not in files]
        return to_reindex, to_remove

    def remove_files(self, paths: list[str]) -> None:
        pset = set(paths)
        self.chunks = [c for c in self.chunks if c.file not in pset]
        for p in paths:
            self.file_shas.pop(p, None)

    def add_chunks(self, file_path: str, sha: str, chunks: list[Chunk]) -> None:
        self.chunks = [c for c in self.chunks if c.file != file_path]
        self.chunks.extend(chunks)
        self.file_shas[file_path] = sha

    def build(self) -> None:
        self._tokens = [tokenize(f"{c.name} {c.kind} {c.file} {c.text}") for c in self.chunks]
        self._bm25 = BM25Okapi(self._tokens) if self._tokens else None
        if self.use_embeddings:
            self._build_vectors()

    def _build_vectors(self) -> None:
        try:
            from sentence_transformers import SentenceTransformer
            import numpy as np
        except ImportError:
            self.use_embeddings = False
            return
        if self._embedder is None:
            self._embedder = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
        texts = [f"{c.kind} {c.name}\n{c.text[:1500]}" for c in self.chunks]
        self._vectors = self._embedder.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    # ---------- search ----------

    def search(self, query: str, k: int = 12) -> list[tuple[Chunk, float]]:
        if not self.chunks or self._bm25 is None:
            return []
        q = tokenize(query)
        scores = self._bm25.get_scores(q)

        if self.use_embeddings and self._vectors is not None and self._embedder is not None:
            import numpy as np
            qv = self._embedder.encode([query], normalize_embeddings=True)[0]
            dense = self._vectors @ qv
            # min-max normalize both, blend
            def norm(a):
                a = np.asarray(a, dtype=float)
                rng = a.max() - a.min()
                return (a - a.min()) / rng if rng > 0 else a * 0
            scores = 0.5 * norm(scores) + 0.5 * norm(dense)

        ranked = sorted(zip(self.chunks, scores), key=lambda x: x[1], reverse=True)
        return [(c, float(s)) for c, s in ranked[:k] if s > 0]

    # ---------- persistence ----------

    def save(self) -> None:
        data = {
            "file_shas": self.file_shas,
            "chunks": [asdict(c) for c in self.chunks],
            "use_embeddings": self.use_embeddings,
        }
        (self.store / "index.json").write_text(json.dumps(data))
        if self._vectors is not None:
            with open(self.store / "vectors.pkl", "wb") as f:
                pickle.dump(self._vectors, f)

    @classmethod
    def load(cls, store_dir: str | Path) -> "HybridIndex":
        store = Path(store_dir)
        idx = cls(store)
        f = store / "index.json"
        if f.exists():
            data = json.loads(f.read_text())
            idx.file_shas = data.get("file_shas", {})
            idx.chunks = [Chunk(**c) for c in data.get("chunks", [])]
            idx.use_embeddings = data.get("use_embeddings", False)
            vf = store / "vectors.pkl"
            if idx.use_embeddings and vf.exists():
                with open(vf, "rb") as fh:
                    idx._vectors = pickle.load(fh)
            idx.build()
        return idx
