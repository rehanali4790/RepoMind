"""Mermaid diagrams generated from the code graph."""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from .graph import CodeGraph


def _mid(s: str) -> str:
    """Mermaid-safe node id."""
    return re.sub(r"[^\w]", "_", s)


def module_diagram(graph: CodeGraph, max_nodes: int = 25) -> str:
    """Directory-level import diagram (most readable at repo scale)."""
    g = graph.g
    dir_edges: dict[tuple[str, str], int] = defaultdict(int)
    dir_files: dict[str, int] = defaultdict(int)

    def dirname(p: str) -> str:
        d = str(Path(p).parent)
        return d if d != "." else "(root)"

    for n, d in g.nodes(data=True):
        if d.get("kind") == "file":
            dir_files[dirname(d["path"])] += 1

    for u, v, d in g.edges(data=True):
        if d.get("kind") != "imports":
            continue
        a, b = dirname(g.nodes[u]["path"]), dirname(g.nodes[v]["path"])
        if a != b:
            dir_edges[(a, b)] += 1

    # keep the most connected dirs
    weight: dict[str, int] = defaultdict(int)
    for (a, b), w in dir_edges.items():
        weight[a] += w
        weight[b] += w
    keep = set(sorted(weight, key=weight.get, reverse=True)[:max_nodes]) or set(dir_files)

    lines = ["flowchart LR"]
    for d in sorted(keep):
        lines.append(f'    {_mid(d)}["{d}<br/><i>{dir_files.get(d, 0)} files</i>"]')
    for (a, b), w in sorted(dir_edges.items(), key=lambda x: -x[1]):
        if a in keep and b in keep:
            label = f"|{w}|" if w > 1 else ""
            lines.append(f"    {_mid(a)} -->{label} {_mid(b)}")
    return "\n".join(lines)


def file_import_diagram(graph: CodeGraph, max_nodes: int = 20) -> str:
    """File-level import diagram, trimmed to most-connected files."""
    g = graph.g
    files = [(n, d["path"]) for n, d in g.nodes(data=True) if d.get("kind") == "file"]
    deg = {n: g.degree(n) for n, _ in files}
    keep = {n for n, _ in sorted(files, key=lambda x: -deg[x[0]])[:max_nodes]}

    lines = ["flowchart TD"]
    for n in sorted(keep):
        lines.append(f'    {_mid(n)}["{g.nodes[n]["path"]}"]')
    for u, v, d in g.edges(data=True):
        if d.get("kind") == "imports" and u in keep and v in keep:
            lines.append(f"    {_mid(u)} --> {_mid(v)}")
    return "\n".join(lines)


def call_diagram(graph: CodeGraph, symbol: str, depth: int = 2, max_nodes: int = 30) -> str:
    """Call graph around a symbol: callers above, callees below."""
    g = graph.g
    roots = graph.find_symbols(symbol)
    if not roots:
        return f"flowchart TD\n    x[\"symbol '{symbol}' not found\"]"

    seen: set[str] = set(roots[:2])
    frontier = list(seen)
    for _ in range(depth):
        nxt = []
        for n in frontier:
            for m in graph.callers_of(n) + graph.callees_of(n):
                if m not in seen and len(seen) < max_nodes:
                    seen.add(m)
                    nxt.append(m)
        frontier = nxt

    lines = ["flowchart TD"]
    for n in sorted(seen):
        d = g.nodes[n]
        label = f'{d.get("name", "?")}<br/><i>{d.get("file", "")}</i>'
        style = ":::root" if n in roots[:2] else ""
        lines.append(f'    {_mid(n)}["{label}"]{style}')
    for u, v, d in g.edges(data=True):
        if d.get("kind") == "calls" and u in seen and v in seen:
            lines.append(f"    {_mid(u)} --> {_mid(v)}")
    lines.append("    classDef root fill:#1a7f37,color:#fff")
    return "\n".join(lines)


def wrap_markdown(title: str, mermaid: str) -> str:
    return f"## {title}\n\n```mermaid\n{mermaid}\n```\n"
