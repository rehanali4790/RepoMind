"""Repo ingestion: walk files, respect .gitignore, detect languages."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

import pathspec

# extension -> tree-sitter language name
LANG_MAP = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
}

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".next", ".nuxt", "coverage", ".pytest_cache", ".mypy_cache", "vendor",
    ".repomind", "site-packages", ".tox", "eggs",
}

MAX_FILE_BYTES = 1_500_000  # skip huge files (bundles, minified)


@dataclass
class SourceFile:
    path: str          # relative path
    abs_path: str
    language: str
    content: str
    sha: str


def _load_gitignore(root: Path) -> pathspec.PathSpec | None:
    gi = root / ".gitignore"
    if gi.exists():
        try:
            return pathspec.PathSpec.from_lines(
                "gitwildmatch", gi.read_text(errors="ignore").splitlines()
            )
        except Exception:
            return None
    return None


def file_sha(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()[:16]


def walk_repo(root: str | Path) -> list[SourceFile]:
    """Walk a repo and return parseable source files."""
    root = Path(root).resolve()
    spec = _load_gitignore(root)
    out: list[SourceFile] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fname in filenames:
            ext = Path(fname).suffix.lower()
            if ext not in LANG_MAP:
                continue
            abs_p = Path(dirpath) / fname
            rel = abs_p.relative_to(root).as_posix()
            if spec and spec.match_file(rel):
                continue
            try:
                if abs_p.stat().st_size > MAX_FILE_BYTES:
                    continue
                content = abs_p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            # skip likely-minified
            if content and max((len(l) for l in content.splitlines()[:50]), default=0) > 5000:
                continue
            out.append(
                SourceFile(
                    path=rel,
                    abs_path=str(abs_p),
                    language=LANG_MAP[ext],
                    content=content,
                    sha=file_sha(content),
                )
            )
    return out
