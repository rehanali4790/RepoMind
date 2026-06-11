"""FastAPI server for the RepoMind web playground."""
from __future__ import annotations

import os
from pathlib import Path

from ..env import env_status, load_env

load_env()
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..diagrams import call_diagram, module_diagram
from ..engine import Engine
from ..github import fetch_issue, issue_to_query, origin_slug, parse_github_url, resolve_repo
from .serialize import bundle_dict

STATIC_DIR = Path(__file__).parent / "static"

POPULAR_REPOS = [
    {"label": "Flask", "url": "https://github.com/pallets/flask"},
    {"label": "FastAPI", "url": "https://github.com/fastapi/fastapi"},
    {"label": "Django", "url": "https://github.com/django/django"},
    {"label": "Requests", "url": "https://github.com/psf/requests"},
    {"label": "Click", "url": "https://github.com/pallets/click"},
    {"label": "This repo", "url": "."},
]

_engines: dict[str, Engine] = {}


def _get_engine(repo: str) -> tuple[Engine, Path]:
    try:
        path = resolve_repo(repo)
    except Exception as e:
        raise HTTPException(400, f"Could not resolve repository: {e}") from e
    key = str(path)
    if key not in _engines:
        _engines[key] = Engine(path)
    return _engines[key], path


def _repo_meta(path: Path) -> dict:
    slug = parse_github_url(str(path)) or origin_slug(path)
    return {
        "path": str(path),
        "name": path.name,
        "github": f"{slug[0]}/{slug[1]}" if slug else None,
    }


class RepoRequest(BaseModel):
    repo: str = Field(..., description="Local path or GitHub URL")


class IndexRequest(RepoRequest):
    force: bool = False


class SearchRequest(RepoRequest):
    query: str
    k: int = 8


class AskRequest(RepoRequest):
    question: str


class ImpactRequest(RepoRequest):
    symbol: str
    depth: int = 3


class DiagramRequest(RepoRequest):
    symbol: str | None = None
    depth: int = 2


class IssueRequest(RepoRequest):
    number: int
    gh: str | None = None


app = FastAPI(
    title="RepoMind Playground",
    description="Interactive codebase intelligence — chat, search, impact, docs.",
    version="0.1.0",
)


@app.get("/api/health")
def health() -> dict:
    st = env_status()
    return {"status": "ok", **st}


@app.get("/api/popular")
def popular() -> list[dict]:
    return POPULAR_REPOS


@app.post("/api/index")
def index_repo(req: IndexRequest) -> dict:
    eng, path = _get_engine(req.repo)
    stats = eng.build(force=req.force)
    return {"repo": _repo_meta(path), "stats": stats}


@app.post("/api/search")
def search(req: SearchRequest) -> dict:
    eng, path = _get_engine(req.repo)
    bundle = eng.search(req.query, k=req.k)
    return {"repo": _repo_meta(path), **bundle_dict(bundle)}


@app.post("/api/ask")
def ask(req: AskRequest) -> dict:
    eng, path = _get_engine(req.repo)
    res = eng.ask(req.question)
    return {
        "repo": _repo_meta(path),
        "question": res["question"],
        "answer": res["answer"],
        "files": res["files"],
        "trace": res["trace"],
        "context_preview": res["context_preview"],
        "llm_available": eng.llm.available,
    }


@app.post("/api/impact")
def impact(req: ImpactRequest) -> dict:
    eng, path = _get_engine(req.repo)
    rep = eng.impact(req.symbol, depth=req.depth)
    return {"repo": _repo_meta(path), **rep}


@app.post("/api/docs")
def docs(req: RepoRequest) -> dict:
    eng, path = _get_engine(req.repo)
    md = eng.generate_docs()
    return {"repo": _repo_meta(path), "markdown": md, "llm_polished": eng.llm.available}


@app.post("/api/diagram")
def diagram(req: DiagramRequest) -> dict:
    eng, path = _get_engine(req.repo)
    eng.ensure_built()
    if req.symbol:
        mmd = call_diagram(eng.graph, req.symbol, depth=req.depth)
        title = f"Call graph: {req.symbol}"
    else:
        mmd = module_diagram(eng.graph)
        title = "Module dependencies"
    return {"repo": _repo_meta(path), "title": title, "mermaid": mmd}


@app.post("/api/issue")
def issue_trace(req: IssueRequest) -> dict:
    eng, path = _get_engine(req.repo)
    slug = parse_github_url(req.repo) or (tuple(req.gh.split("/")) if req.gh else None)
    if slug is None:
        slug = origin_slug(path)
    if slug is None:
        raise HTTPException(400, "Cannot determine GitHub repo — pass owner/name in gh field")

    token = os.environ.get("GITHUB_TOKEN")
    try:
        iss = fetch_issue(slug[0], slug[1], req.number, token=token)
    except Exception as e:
        msg = str(e)
        if "403" in msg or "rate limit" in msg.lower():
            raise HTTPException(
                429,
                "GitHub API rate limit. Set GITHUB_TOKEN for 5,000 req/hr.",
            ) from e
        if "404" in msg:
            raise HTTPException(404, f"Issue #{req.number} not found in {slug[0]}/{slug[1]}") from e
        raise HTTPException(502, f"Failed to fetch issue: {msg[:200]}") from e

    query = issue_to_query(iss)
    eng.ensure_built()
    bundle = eng.retriever.retrieve(query, k=10)

    analysis = None
    if eng.llm.available:
        from ..engine import SYSTEM_PROMPT

        user = (
            f"GitHub issue #{req.number}: {iss['title']}\n\n{iss['body'][:3000]}\n\n"
            f"Repository context:\n\n{bundle.to_prompt()}\n\n"
            "Pinpoint the most likely location(s) of this issue and explain why."
        )
        analysis = eng.llm.ask(SYSTEM_PROMPT, user)

    return {
        "repo": _repo_meta(path),
        "issue": iss,
        "query": query,
        **bundle_dict(bundle),
        "analysis": analysis,
        "llm_available": eng.llm.available,
    }


@app.get("/")
def playground() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
