"""LLM layer (OpenAI API) + top-level engine."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .graph import CodeGraph
from .index import HybridIndex, chunk_file
from .ingest import walk_repo
from .parser import FileSymbols, parse_file
from .retrieval import ContextBundle, Retriever

SYSTEM_PROMPT = """You are RepoMind, an expert codebase analyst.
You answer questions about a codebase using ONLY the provided context chunks.
Rules:
- Cite files and line ranges for every claim, e.g. (src/auth.py:42-67).
- If context is insufficient, say what's missing and suggest where to look.
- When tracing behavior, show the call chain across files explicitly.
- Be concise. Code over prose where possible."""


class LLM:
    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o")
        self._client = None

    @property
    def available(self) -> bool:
        return bool(os.environ.get("OPENAI_API_KEY"))

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI()
        return self._client

    def ask(self, system: str, user: str, max_tokens: int = 2000) -> str:
        return self.ask_messages(system, [{"role": "user", "content": user}], max_tokens)

    def ask_messages(self, system: str, messages: list[dict], max_tokens: int = 4000) -> str:
        client = self._get_client()
        resp = client.chat.completions.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, *messages],
        )
        return resp.choices[0].message.content or ""


class Engine:
    """Ties everything together. State lives in <repo>/.repomind/."""

    def __init__(self, repo_path: str | Path, use_embeddings: bool = False):
        self.repo = Path(repo_path).resolve()
        self.store = self.repo / ".repomind"
        self.store.mkdir(exist_ok=True)
        self.index = HybridIndex.load(self.store)
        self.index.use_embeddings = use_embeddings or self.index.use_embeddings
        self.graph = CodeGraph()
        self.llm = LLM()
        self._parsed: list[FileSymbols] = []
        self.retriever: Retriever | None = None

    # ---------- indexing ----------

    def build(self, force: bool = False) -> dict:
        t0 = time.time()
        files = walk_repo(self.repo)
        shas = {f.path: f.sha for f in files}
        by_path = {f.path: f for f in files}

        if force:
            self.index = HybridIndex(self.store, use_embeddings=self.index.use_embeddings)
            to_reindex, to_remove = list(shas.keys()), []
        else:
            to_reindex, to_remove = self.index.changed_files(shas)

        self.index.remove_files(to_remove)

        parsed_new = 0
        for path in to_reindex:
            sf = by_path[path]
            fs = parse_file(sf)
            if fs is None:
                continue
            chunks = chunk_file(fs, sf.content)
            self.index.add_chunks(path, sf.sha, chunks)
            parsed_new += 1

        self.index.build()
        self.index.save()

        # graph is rebuilt fully (cheap) from all current files
        self._parsed = []
        self.graph = CodeGraph()
        for sf in files:
            fs = parse_file(sf)
            if fs:
                self._parsed.append(fs)
                self.graph.add_file(fs)
        self.graph.link_imports(self._parsed)
        self.graph.link_calls(self._parsed)

        self.retriever = Retriever(self.index, self.graph)
        return {
            "files_seen": len(files),
            "files_reindexed": parsed_new,
            "files_removed": len(to_remove),
            "chunks": len(self.index.chunks),
            "graph": self.graph.stats(),
            "seconds": round(time.time() - t0, 2),
        }

    def ensure_built(self) -> None:
        if self.retriever is None:
            self.build()

    # ---------- queries ----------

    def search(self, query: str, k: int = 8) -> ContextBundle:
        self.ensure_built()
        return self.retriever.retrieve(query, k=k)

    def ask(self, question: str) -> dict:
        self.ensure_built()
        bundle = self.retriever.retrieve(question, k=8)
        result = {
            "question": question,
            "files": bundle.files(),
            "trace": bundle.trace,
            "answer": None,
            "context_preview": [
                f"{it.chunk.file}:{it.chunk.start_line}-{it.chunk.end_line} [{it.why}] {it.chunk.kind} {it.chunk.name}"
                for it in bundle.items[:12]
            ],
        }
        if self.llm.available:
            user = f"Question: {question}\n\nContext from the repository:\n\n{bundle.to_prompt()}"
            result["answer"] = self.llm.ask(SYSTEM_PROMPT, user)
        return result

    def impact(self, symbol: str, depth: int = 3) -> dict:
        self.ensure_built()
        return self.retriever.impact(symbol, depth=depth)

    # ---------- docs ----------

    def generate_docs(self) -> str:
        """Architecture doc: graph-derived structure, LLM-polished if key present."""
        self.ensure_built()
        g = self.graph

        # most-imported files = core modules
        import_counts: dict[str, int] = {}
        for u, v, d in g.g.edges(data=True):
            if d.get("kind") == "imports":
                p = g.g.nodes[v].get("path")
                if p:
                    import_counts[p] = import_counts.get(p, 0) + 1
        core = sorted(import_counts.items(), key=lambda x: -x[1])[:10]

        # entrypoints: files importing others but never imported
        files = [n for n, d in g.g.nodes(data=True) if d.get("kind") == "file"]
        entry = []
        for f in files:
            imported = any(d.get("kind") == "imports" for _, _, d in g.g.in_edges(f, data=True))
            imports_others = any(d.get("kind") == "imports" for _, _, d in g.g.out_edges(f, data=True))
            if imports_others and not imported:
                entry.append(g.g.nodes[f]["path"])

        stats = g.stats()
        from .diagrams import module_diagram
        lines = [
            f"# Architecture: {self.repo.name}",
            "",
            f"**Files:** {stats['nodes'].get('file', 0)} | "
            f"**Symbols:** {stats['total_nodes'] - stats['nodes'].get('file', 0)} | "
            f"**Import edges:** {stats['edges'].get('imports', 0)} | "
            f"**Call edges:** {stats['edges'].get('calls', 0)}",
            "",
            "## Module dependency diagram",
            "",
            "```mermaid",
            module_diagram(g),
            "```",
            "",
            "## Entry points",
            *(f"- `{e}`" for e in entry[:10]),
            "",
            "## Core modules (most imported)",
            *(f"- `{p}` — imported by {n} files" for p, n in core),
            "",
            "## Module map",
        ]
        for fs in sorted(self._parsed, key=lambda x: x.file)[:60]:
            syms = ", ".join(f"`{s.name}`" for s in fs.symbols[:8])
            lines.append(f"- **{fs.file}**: {syms}" if syms else f"- **{fs.file}**")

        skeleton = "\n".join(lines)

        if self.llm.available:
            user = (
                "Rewrite this auto-extracted architecture skeleton into a clear, "
                "well-organized ARCHITECTURE.md with an overview paragraph, "
                "data-flow description, and onboarding pointers. Keep all file "
                "references and keep the ```mermaid``` block verbatim.\n\n"
                + skeleton
            )
            return self.llm.ask(SYSTEM_PROMPT, user, max_tokens=3000)
        return skeleton
