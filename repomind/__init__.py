"""RepoMind: AI-native codebase understanding — chat, agent, living docs."""
from .env import load_env

load_env()

__version__ = "0.1.0"

from .engine import Engine
from .agent import Agent

__all__ = ["Engine", "Agent", "__version__"]
