"""Code graph: nodes = files + symbols, edges = contains/imports/calls."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import networkx as nx

from .parser import FileSymbols


class CodeGraph:
    """Directed graph of the codebase.

    Node ids:
      file:<relpath>
      sym:<relpath>::<qualname>
    Edge kinds (attr 'kind'):
      contains  file -> symbol
      imports   file -> file
      calls     symbol -> symbol
    """

    def __init__(self) -> None:
        self.g = nx.DiGraph()
        self._name_index: dict[str, list[str]] = defaultdict(list)  # symbol name -> node ids

    # ---------- build ----------

    def add_file(self, fs: FileSymbols) -> None:
        fid = f"file:{fs.file}"
        self.g.add_node(fid, kind="file", path=fs.file, language=fs.language, sha=fs.sha)
        for sym in fs.symbols:
            sid = f"sym:{sym.qualname}"
            self.g.add_node(
                sid,
                kind=sym.kind,
                name=sym.name,
                file=sym.file,
                start_line=sym.start_line,
                end_line=sym.end_line,
                parent=sym.parent or "",
            )
            self.g.add_edge(fid, sid, kind="contains")
            self._name_index[sym.name].append(sid)

    def link_imports(self, all_files: list[FileSymbols]) -> None:
        """Resolve import strings to repo files (best-effort)."""
        by_stem: dict[str, list[str]] = defaultdict(list)
        by_path: dict[str, str] = {}
        for fs in all_files:
            p = Path(fs.file)
            by_stem[p.stem].append(fs.file)
            by_path[fs.file] = fs.file
            by_path[p.as_posix().rsplit(".", 1)[0]] = fs.file  # without extension

        for fs in all_files:
            src_id = f"file:{fs.file}"
            src_dir = Path(fs.file).parent
            for imp in fs.imports:
                target = self._resolve_import(imp, src_dir, by_stem, by_path)
                if target and target != fs.file:
                    self.g.add_edge(src_id, f"file:{target}", kind="imports", raw=imp)

    @staticmethod
    def _resolve_import(imp: str, src_dir: Path, by_stem, by_path) -> str | None:
        imp = imp.strip()
        # relative paths (JS/TS style)
        if imp.startswith("."):
            cand = (src_dir / imp).as_posix()
            cand = cand.replace("../", "").replace("./", "") if cand.startswith("./") else cand
            norm = Path(src_dir, imp).resolve().as_posix()
            # normalize against repo-relative keys
            for suffix in ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js", ".py"):
                key = (Path(src_dir) / (imp + suffix)).as_posix()
                key = str(Path(key))  # collapse ../
                key = Path(key).as_posix()
                # manual normalization of ..
                parts: list[str] = []
                for p in key.split("/"):
                    if p == "..":
                        if parts:
                            parts.pop()
                    elif p not in (".", ""):
                        parts.append(p)
                key2 = "/".join(parts)
                if key2 in by_path:
                    return by_path[key2]
                k_noext = key2.rsplit(".", 1)[0] if "." in Path(key2).name else key2
                if k_noext in by_path:
                    return by_path[k_noext]
        # dotted module (python/java style): try last segment as stem
        last = imp.replace("::", ".").split(".")[-1].split("/")[-1]
        hits = by_stem.get(last, [])
        if len(hits) == 1:
            return hits[0]
        # python dotted path -> file path
        as_path = imp.replace(".", "/")
        if as_path in by_path:
            return by_path[as_path]
        return None

    def link_calls(self, all_files: list[FileSymbols]) -> None:
        """Link symbol -> symbol call edges by name (best-effort, repo-local)."""
        for fs in all_files:
            for sym in fs.symbols:
                src_id = f"sym:{sym.qualname}"
                for called in set(sym.calls):
                    targets = self._name_index.get(called, [])
                    if not targets or len(targets) > 5:  # too ambiguous
                        continue
                    # prefer same-file target
                    same_file = [t for t in targets if self.g.nodes[t].get("file") == sym.file]
                    chosen = same_file or targets
                    for t in chosen[:3]:
                        if t != src_id:
                            self.g.add_edge(src_id, t, kind="calls")

    # ---------- query ----------

    def find_symbols(self, name: str) -> list[str]:
        exact = self._name_index.get(name, [])
        if exact:
            return exact
        low = name.lower()
        return [
            nid for n, ids in self._name_index.items() if low in n.lower() for nid in ids
        ][:20]

    def callers_of(self, node_id: str) -> list[str]:
        return [u for u, _, d in self.g.in_edges(node_id, data=True) if d.get("kind") == "calls"]

    def callees_of(self, node_id: str) -> list[str]:
        return [v for _, v, d in self.g.out_edges(node_id, data=True) if d.get("kind") == "calls"]

    def file_importers(self, file_path: str) -> list[str]:
        fid = f"file:{file_path}"
        if fid not in self.g:
            return []
        return [
            self.g.nodes[u]["path"]
            for u, _, d in self.g.in_edges(fid, data=True)
            if d.get("kind") == "imports"
        ]

    def impact_of(self, node_id: str, depth: int = 3) -> list[str]:
        """What might break if this node changes: reverse reachability."""
        if node_id not in self.g:
            return []
        rev = self.g.reverse(copy=False)
        seen = {node_id}
        frontier = [node_id]
        out: list[str] = []
        for _ in range(depth):
            nxt = []
            for n in frontier:
                for m in rev.successors(n):
                    if m not in seen:
                        seen.add(m)
                        nxt.append(m)
                        out.append(m)
            frontier = nxt
        return out

    def neighbors_context(self, node_id: str) -> dict:
        """One-hop context bundle for retrieval expansion."""
        if node_id not in self.g:
            return {"callers": [], "callees": [], "file": None, "importers": []}
        data = self.g.nodes[node_id]
        file_path = data.get("file") or data.get("path")
        return {
            "callers": self.callers_of(node_id),
            "callees": self.callees_of(node_id),
            "file": file_path,
            "importers": self.file_importers(file_path) if file_path else [],
        }

    def stats(self) -> dict:
        kinds = defaultdict(int)
        for _, d in self.g.nodes(data=True):
            kinds[d.get("kind", "?")] += 1
        ekinds = defaultdict(int)
        for _, _, d in self.g.edges(data=True):
            ekinds[d.get("kind", "?")] += 1
        return {"nodes": dict(kinds), "edges": dict(ekinds), "total_nodes": self.g.number_of_nodes()}
