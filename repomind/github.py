"""GitHub integration: index-by-URL and issue-driven retrieval."""
from __future__ import annotations

import json
import re
import subprocess
import urllib.request
from pathlib import Path

GH_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)

CACHE_DIR = Path.home() / ".repomind" / "repos"


def parse_github_url(url: str) -> tuple[str, str] | None:
    m = GH_URL_RE.match(url.strip())
    return (m.group(1), m.group(2)) if m else None


def resolve_repo(target: str) -> Path:
    """Accept a local path or a GitHub URL. URLs are shallow-cloned to cache."""
    gh = parse_github_url(target)
    if gh is None:
        return Path(target).resolve()
    owner, name = gh
    dest = CACHE_DIR / owner / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if (dest / ".git").exists():
        subprocess.run(["git", "-C", str(dest), "pull", "--ff-only", "-q"],
                       capture_output=True, timeout=120)
    else:
        subprocess.run(
            ["git", "clone", "--depth", "1", "-q", f"https://github.com/{owner}/{name}.git", str(dest)],
            check=True, capture_output=True, timeout=300,
        )
    return dest


def origin_slug(repo_path: Path) -> tuple[str, str] | None:
    """owner/name from the repo's git origin, if it's a GitHub remote."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_path), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        return parse_github_url(out)
    except Exception:
        return None


def fetch_issue(owner: str, name: str, number: int, token: str | None = None) -> dict:
    """Fetch issue title/body/labels + first comments via GitHub REST API."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "repomind"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def _get(url: str):
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())

    base = f"https://api.github.com/repos/{owner}/{name}/issues/{number}"
    issue = _get(base)
    comments = []
    if issue.get("comments", 0):
        try:
            comments = [c.get("body", "") for c in _get(base + "/comments")[:5]]
        except Exception:
            pass
    return {
        "number": number,
        "title": issue.get("title", ""),
        "body": issue.get("body") or "",
        "labels": [l["name"] for l in issue.get("labels", [])],
        "state": issue.get("state", ""),
        "comments": comments,
    }


def issue_to_query(issue: dict) -> str:
    """Distill an issue into a retrieval query: title + code-ish tokens from body."""
    body = issue["body"][:2000]
    # pull identifiers, paths, and backticked tokens — the signal in bug reports
    code_tokens = re.findall(r"`([^`\n]{2,60})`", body)
    paths = re.findall(r"[\w/]+\.\w{1,4}", body)
    idents = re.findall(r"\b[a-z_]+_[a-z_]+\b|\b[a-z]+[A-Z]\w+\b", body)
    extra = " ".join(dict.fromkeys(code_tokens + paths + idents[:10]))
    return f"{issue['title']} {extra}".strip()
