"""Load .env from the project root (or cwd)."""
from __future__ import annotations

from pathlib import Path

_LOADED: Path | None = None


def load_env() -> Path | None:
    """Load the first .env found. Returns its path, or None."""
    global _LOADED
    if _LOADED is not None:
        return _LOADED

    try:
        from dotenv import load_dotenv
    except ImportError:
        return None

    root = Path(__file__).resolve().parent.parent
    for candidate in (root / ".env", Path.cwd() / ".env"):
        if candidate.is_file():
            load_dotenv(candidate, override=False)
            _LOADED = candidate
            return candidate
    return None


def env_status() -> dict:
    import os

    load_env()
    loaded = _LOADED
    key = os.environ.get("OPENAI_API_KEY", "")
    return {
        "env_file": str(loaded) if loaded else None,
        "llm": bool(key and key not in ("", "sk-...", "sk-your-key-here")),
        "github_token": bool(os.environ.get("GITHUB_TOKEN")),
    }
