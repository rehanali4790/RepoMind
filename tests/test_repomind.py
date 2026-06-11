"""End-to-end tests on a synthetic mini-repo."""
import textwrap
from pathlib import Path

import pytest

from repomind.engine import Engine
from repomind.ingest import walk_repo
from repomind.parser import parse_file


@pytest.fixture
def mini_repo(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "auth.py").write_text(textwrap.dedent('''
        """Authentication module."""
        import hashlib
        from app.db import get_user

        def hash_password(pw: str) -> str:
            """Hash a password."""
            return hashlib.sha256(pw.encode()).hexdigest()

        def login(username, password):
            """Log a user in."""
            user = get_user(username)
            if user and user["pw"] == hash_password(password):
                return create_session(user)
            return None

        def create_session(user):
            return {"sid": "abc", "user": user}
    '''))
    (tmp_path / "app" / "db.py").write_text(textwrap.dedent('''
        USERS = {}

        def get_user(name):
            return USERS.get(name)

        def save_user(name, data):
            USERS[name] = data
    '''))
    (tmp_path / "app" / "api.py").write_text(textwrap.dedent('''
        from app.auth import login

        def handle_login(req):
            return login(req["user"], req["pw"])
    '''))
    (tmp_path / "web.ts").write_text(textwrap.dedent('''
        import { handleLogin } from "./app/api";

        export function onSubmit(form: any) {
            return handleLogin(form);
        }

        class SessionStore {
            save(s: any) { return s; }
        }
    '''))
    return tmp_path


def test_ingest_and_parse(mini_repo):
    files = walk_repo(mini_repo)
    paths = {f.path for f in files}
    assert "app/auth.py" in paths and "web.ts" in paths

    auth = next(f for f in files if f.path == "app/auth.py")
    fs = parse_file(auth)
    names = {s.name for s in fs.symbols}
    assert {"hash_password", "login", "create_session"} <= names
    assert "app.db" in fs.imports

    login_sym = next(s for s in fs.symbols if s.name == "login")
    assert "get_user" in login_sym.calls
    assert "hash_password" in login_sym.calls
    assert login_sym.docstring and "Log a user" in login_sym.docstring


def test_typescript_parse(mini_repo):
    files = walk_repo(mini_repo)
    ts = next(f for f in files if f.path == "web.ts")
    fs = parse_file(ts)
    names = {s.name for s in fs.symbols}
    assert "onSubmit" in names
    assert "SessionStore" in names
    save = next(s for s in fs.symbols if s.name == "save")
    assert save.parent == "SessionStore"


def test_graph_calls_and_imports(mini_repo):
    eng = Engine(mini_repo)
    eng.build()
    g = eng.graph

    # call edge: login -> hash_password
    login_ids = g.find_symbols("login")
    assert login_ids
    callees = set()
    for lid in login_ids:
        callees.update(g.g.nodes[c]["name"] for c in g.callees_of(lid))
    assert "hash_password" in callees

    # import edge: api.py imports auth.py
    importers = g.file_importers("app/auth.py")
    assert "app/api.py" in importers


def test_impact_analysis(mini_repo):
    eng = Engine(mini_repo)
    eng.build()
    rep = eng.impact("hash_password")
    joined = " ".join(rep["impacted"])
    assert "login" in joined  # login calls hash_password -> impacted


def test_search_and_retrieve(mini_repo):
    eng = Engine(mini_repo)
    eng.build()
    bundle = eng.search("how does password hashing work")
    assert bundle.items
    top_files = bundle.files()
    assert "app/auth.py" in top_files
    # graph expansion should pull caller context
    whys = {it.why for it in bundle.items}
    assert "search" in whys


def test_incremental_update(mini_repo):
    eng = Engine(mini_repo)
    s1 = eng.build()
    assert s1["files_reindexed"] == s1["files_seen"]

    # no changes -> nothing reindexed
    eng2 = Engine(mini_repo)
    s2 = eng2.build()
    assert s2["files_reindexed"] == 0

    # touch one file -> only it reindexes
    p = mini_repo / "app" / "db.py"
    p.write_text(p.read_text() + "\ndef delete_user(name):\n    USERS.pop(name, None)\n")
    eng3 = Engine(mini_repo)
    s3 = eng3.build()
    assert s3["files_reindexed"] == 1
    assert any(c.name == "delete_user" for c in eng3.index.chunks)


def test_docs_generation(mini_repo):
    eng = Engine(mini_repo)
    eng.build()
    md = eng.generate_docs()
    assert "# Architecture" in md
    assert "app/auth.py" in md


def test_ask_without_llm(mini_repo, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    eng = Engine(mini_repo)
    eng.build()
    res = eng.ask("where is login handled?")
    assert res["answer"] is None
    assert res["context_preview"]
    assert any("auth.py" in f for f in res["files"])


def test_github_url_parsing():
    from repomind.github import parse_github_url, issue_to_query
    assert parse_github_url("https://github.com/pallets/flask") == ("pallets", "flask")
    assert parse_github_url("github.com/a/b.git") == ("a", "b")
    assert parse_github_url("/local/path") is None
    q = issue_to_query({"title": "rate limit bug", "body": "fails in `check_limit()` at src/api.py line 4"})
    assert "rate limit bug" in q and "check_limit" in q and "src/api.py" in q


def test_diagrams(mini_repo):
    from repomind.diagrams import module_diagram, call_diagram
    eng = Engine(mini_repo)
    eng.build()
    mod = module_diagram(eng.graph)
    assert mod.startswith("flowchart") and "app" in mod
    call = call_diagram(eng.graph, "login")
    assert "login" in call and "hash_password" in call
    missing = call_diagram(eng.graph, "no_such_symbol_xyz")
    assert "not found" in missing


class ScriptedLLM:
    """Fake LLM returning queued responses; records what it was asked."""
    available = True
    def __init__(self, responses):
        self.responses = list(responses)
        self.received = []
    def ask_messages(self, system, messages, max_tokens=4000):
        self.received.append(messages[-1]["content"])
        return self.responses.pop(0)
    def ask(self, system, user, max_tokens=2000):
        return self.ask_messages(system, [{"role": "user", "content": user}])


@pytest.fixture
def agent_repo(tmp_path: Path) -> Path:
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n    return a + b\n"
    )
    (tmp_path / "test_calc.py").write_text(
        "from calc import add, multiply\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n"
        "def test_multiply():\n    assert multiply(3, 4) == 12\n"
    )
    return tmp_path


BAD_ATTEMPT = '''PLAN:
1. Add multiply function to calc.py

<<<EDIT file="calc.py">>>
<<<SEARCH>>>
def add(a, b):
    return a + b
<<<REPLACE>>>
def add(a, b):
    return a + b

def multiply(a, b):
    return a + b
<<<END>>>

VERIFY: python3 -m pytest test_calc.py -q
'''

FIX_ATTEMPT = '''Analyzed the failure: multiply uses + instead of *.

<<<EDIT file="calc.py">>>
<<<SEARCH>>>
def multiply(a, b):
    return a + b
<<<REPLACE>>>
def multiply(a, b):
    return a * b
<<<END>>>

VERIFY: python3 -m pytest test_calc.py -q
'''


def test_agent_retry_loop_converges(agent_repo):
    from repomind.agent import Agent
    eng = Engine(agent_repo)
    eng.build()
    eng.llm = ScriptedLLM([BAD_ATTEMPT, FIX_ATTEMPT])
    ag = Agent(eng)
    res = ag.run("add a multiply function", apply=True, max_iters=3)

    assert res.success
    assert len(res.iterations) == 2
    assert res.iterations[0].verify_exit != 0      # first attempt failed pytest
    assert res.iterations[1].verify_exit == 0      # fix passed
    # failure feedback contained the pytest output and current file state
    assert "VERIFICATION FAILED" in eng.llm.received[1]
    assert "test_multiply" in eng.llm.received[1]
    assert "current calc.py" in eng.llm.received[1]
    # final file is correct
    assert "return a * b" in (agent_repo / "calc.py").read_text()
    # reindex picked up the new symbol
    assert any(c.name == "multiply" for c in eng.index.chunks)


def test_agent_rollback_on_failure(agent_repo):
    from repomind.agent import Agent
    eng = Engine(agent_repo)
    eng.build()
    original = (agent_repo / "calc.py").read_text()
    # model never fixes it: same bad edit, then a second bad variant
    eng.llm = ScriptedLLM([BAD_ATTEMPT, "PLAN:\n1. give up\n\nVERIFY: none"])
    ag = Agent(eng)
    res = ag.run("add multiply", apply=True, max_iters=2)

    assert not res.success
    assert res.rolled_back
    assert (agent_repo / "calc.py").read_text() == original  # restored


def test_agent_dry_run(agent_repo):
    from repomind.agent import Agent
    eng = Engine(agent_repo)
    eng.build()
    original = (agent_repo / "calc.py").read_text()
    eng.llm = ScriptedLLM([BAD_ATTEMPT])
    res = Agent(eng).run("add multiply", apply=False)
    assert res.iterations[0].edits          # proposal exists
    assert (agent_repo / "calc.py").read_text() == original  # nothing touched
