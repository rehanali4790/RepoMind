"""Hybrid retrieval: index search -> graph expansion -> ranked context bundle.

This is the differentiator: embeddings find candidates, the graph pulls in
callers/callees/importers so answers can trace across files.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .graph import CodeGraph
from .index import Chunk, HybridIndex


@dataclass
class RetrievedItem:
    chunk: Chunk
    score: float
    why: str  # "search" | "caller" | "callee" | "importer" | "same-file"


@dataclass
class ContextBundle:
    query: str
    items: list[RetrievedItem] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)  # human-readable expansion trail

    def files(self) -> list[str]:
        seen, out = set(), []
        for it in self.items:
            if it.chunk.file not in seen:
                seen.add(it.chunk.file)
                out.append(it.chunk.file)
        return out

    def to_prompt(self, max_chars: int = 24000) -> str:
        parts, used = [], 0
        for it in self.items:
            c = it.chunk
            block = (
                f"### {c.file} (lines {c.start_line}-{c.end_line}) "
                f"[{c.kind} {c.name}] via:{it.why}\n```{c.language}\n{c.text}\n```\n"
            )
            if used + len(block) > max_chars:
                break
            parts.append(block)
            used += len(block)
        return "\n".join(parts)


class Retriever:
    def __init__(self, index: HybridIndex, graph: CodeGraph):
        self.index = index
        self.graph = graph
        self._chunk_by_id = {c.id: c for c in index.chunks}
        # map symbol node id -> chunk id
        self._sym_to_chunk: dict[str, str] = {}
        for c in index.chunks:
            if c.kind != "module":
                base = c.id.split("#part")[0]
                qual = base.split("::", 1)[1] if "::" in base else c.name
                self._sym_to_chunk[f"sym:{c.file}::{qual}"] = c.id

    def _chunk_for_sym(self, sym_id: str) -> Chunk | None:
        cid = self._sym_to_chunk.get(sym_id)
        return self._chunk_by_id.get(cid) if cid else None

    def retrieve(self, query: str, k: int = 8, expand: bool = True) -> ContextBundle:
        bundle = ContextBundle(query=query)
        hits = self.index.search(query, k=k)
        seen_ids: set[str] = set()

        for chunk, score in hits:
            if chunk.id in seen_ids:
                continue
            seen_ids.add(chunk.id)
            bundle.items.append(RetrievedItem(chunk=chunk, score=score, why="search"))

        if not expand:
            return bundle

        # graph expansion on top hits
        for it in list(bundle.items[:4]):
            c = it.chunk
            qual = c.id.split("#part")[0].split("::", 1)[-1]
            sym_id = f"sym:{c.file}::{qual}"
            ctx = self.graph.neighbors_context(sym_id)

            for caller in ctx["callers"][:3]:
                cc = self._chunk_for_sym(caller)
                if cc and cc.id not in seen_ids:
                    seen_ids.add(cc.id)
                    bundle.items.append(RetrievedItem(cc, it.score * 0.6, "caller"))
                    bundle.trace.append(f"{caller.split('::')[-1]} calls {c.name} ({cc.file})")

            for callee in ctx["callees"][:3]:
                cc = self._chunk_for_sym(callee)
                if cc and cc.id not in seen_ids:
                    seen_ids.add(cc.id)
                    bundle.items.append(RetrievedItem(cc, it.score * 0.5, "callee"))
                    bundle.trace.append(f"{c.name} calls {callee.split('::')[-1]} ({cc.file})")

            for imp_file in (ctx["importers"] or [])[:2]:
                mod = self._chunk_by_id.get(f"{imp_file}::__module__")
                if mod and mod.id not in seen_ids:
                    seen_ids.add(mod.id)
                    bundle.items.append(RetrievedItem(mod, it.score * 0.3, "importer"))
                    bundle.trace.append(f"{imp_file} imports {c.file}")

        bundle.items.sort(key=lambda x: x.score, reverse=True)
        return bundle

    def impact(self, symbol_name: str, depth: int = 3) -> dict:
        """'What breaks if I change X' — pure graph query."""
        node_ids = self.graph.find_symbols(symbol_name)
        report: dict = {"symbol": symbol_name, "matches": [], "impacted": []}
        for nid in node_ids[:3]:
            data = self.graph.g.nodes[nid]
            report["matches"].append(f"{data.get('file')}::{data.get('name')} ({data.get('kind')})")
            for imp in self.graph.impact_of(nid, depth=depth):
                d = self.graph.g.nodes[imp]
                label = d.get("path") or f"{d.get('file')}::{d.get('name')}"
                if label not in report["impacted"]:
                    report["impacted"].append(label)
        return report
