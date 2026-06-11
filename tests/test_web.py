"""Web playground API tests."""
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from repomind.web.server import app


@pytest.fixture
def mini_repo(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "auth.py").write_text(textwrap.dedent("""
        import hashlib

        def hash_password(pw: str) -> str:
            return hashlib.sha256(pw.encode()).hexdigest()

        def login(username, password):
            if hash_password(password):
                return True
            return None
    """))
    return tmp_path


def test_health_and_playground():
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    r = client.get("/")
    assert r.status_code == 200
    assert "RepoMind" in r.text

    r = client.get("/api/popular")
    assert r.status_code == 200
    assert len(r.json()) >= 1


def test_index_and_search(mini_repo: Path):
    client = TestClient(app)
    repo = str(mini_repo)

    r = client.post("/api/index", json={"repo": repo, "force": True})
    assert r.status_code == 200
    data = r.json()
    assert data["stats"]["chunks"] > 0

    r = client.post("/api/search", json={"repo": repo, "query": "hash_password"})
    assert r.status_code == 200
    hits = r.json()
    assert "items" in hits and "trace" in hits

    r = client.post("/api/impact", json={"repo": repo, "symbol": "hash_password"})
    assert r.status_code == 200
    assert r.json()["matches"]
