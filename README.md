# RepoMind

**Understand any codebase in minutes.** Point RepoMind at a GitHub repo or local project — it builds a code graph (imports + calls), indexes symbols, and lets you **search**, **trace**, **chat**, and **map blast radius** across files.

Copilot is keystroke-level. **RepoMind is architecture-level.**

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#web-playground">Web UI</a> ·
  <a href="#features">Features</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#configuration">Config</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-blue.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License">
  <img src="https://img.shields.io/badge/LLM-optional-lightgrey.svg" alt="LLM optional">
  <img src="https://img.shields.io/badge/self--hosted-yes-brightgreen.svg" alt="Self-hosted">
</p>

---

## The problem

Every developer hits the same wall:

- **Onboarding** — 200 files, stale README, tribal knowledge
- **Cross-file bugs** — the fix spans 10 modules; grep only finds strings
- **Refactor fear** — “What breaks if I change this function?”
- **Generic AI** — paste code into ChatGPT; no graph, no structure, no citations

RepoMind indexes the **structure** of your code — functions, classes, imports, call sites — then traces relationships across the repo.

---

## Quick start

```bash
git clone https://github.com/rehanali4790/RepoMind.git && cd repomind
pip install -e ".[web]"

# Index any repo (local path or GitHub URL)
repomind index https://github.com/pallets/flask

# No API key needed — search + graph trace
repomind search "how are blueprints registered" https://github.com/pallets/flask
repomind impact url_for https://github.com/pallets/flask
repomind diagram https://github.com/pallets/flask -s url_for -o CALLGRAPH.md
```

**With an OpenAI key** (Chat, Docs polish, Agent):

```bash
cp .env.example .env   # add OPENAI_API_KEY=sk-...
repomind ask "how does routing work?" https://github.com/pallets/flask
```

---

## Web playground

The fastest way to try it — paste a repo URL, build the index, explore in the browser.

```bash
pip install -e ".[web]"
repomind web
# → http://127.0.0.1:8765
```

| Tab | What it does | API key? |
|-----|----------------|----------|
| **Search** | Hybrid search + graph expansion trail | No |
| **Impact** | Blast-radius: what depends on a symbol | No |
| **Diagram** | Mermaid module / call graphs | No |
| **Docs** | Auto-generated `ARCHITECTURE.md` | Optional |
| **Chat** | Ask questions with file:line citations | Yes |
| **Issue trace** | GitHub issue → likely code locations | Optional |

> **Agent** (plan → edit → test → retry) is CLI-only for now: `repomind agent "task" . --apply`

---

## Features

### Search that follows the wires

Not grep. Not random token chunks. RepoMind chunks at **function/class boundaries**, ranks with BM25, then **expands through the code graph** — callers, callees, importers.

```
repomind search "rate limiting" .
```

You get ranked snippets **and** a human-readable trace: `middleware calls rate_limit (api/limiter.py)`.

### Impact analysis

Pure graph — no LLM, instant.

```
repomind impact url_for https://github.com/pallets/flask
```

On Flask: **111 affected symbols** across src, tests, and examples in milliseconds.

### Living docs + diagrams

```
repomind docs .                              # ARCHITECTURE.md with Mermaid
repomind diagram .                           # module dependency map
repomind diagram . -s register_blueprint     # call graph around a symbol
```

### GitHub-native

```
repomind index https://github.com/pallets/flask   # shallow clone + cache
repomind issue 5500 https://github.com/pallets/flask   # issue → code trace
repomind hook .                                   # auto-reindex on commit
```

### Agent loop (CLI)

```
repomind agent "add multiply with tests" . --apply -n 3 --verify-cmd "pytest -q"
```

Plan → search/replace edits → run tests → feed failures back → retry. Snapshots + rollback on failure.

---

## How it works

```mermaid
flowchart LR
    A[Repo / GitHub URL] --> B[Tree-sitter parser]
    B --> C[Code graph]
    B --> D[Symbol chunks]
    D --> E[BM25 index]
    C --> F[Graph expansion]
    E --> F
    F --> G[Search / Impact / Chat]
```

| Module | Role |
|--------|------|
| `ingest.py` | Walk repo, `.gitignore`, SHA hashing |
| `parser.py` | Symbols, imports, calls — 12 languages |
| `graph.py` | NetworkX: `imports`, `calls`, `impact_of()` |
| `index.py` | Symbol-aware chunks, incremental BM25 |
| `retrieval.py` | Search → graph expansion → ranked context |
| `engine.py` | Orchestration + optional OpenAI |
| `agent.py` | Multi-step edit + verify loop |
| `web/` | FastAPI playground |

Index state lives in `<repo>/.repomind/` (gitignored).

---

## Languages

Python · JavaScript · TypeScript/TSX · Go · Rust · Java · Ruby · C · C++ · C# · PHP

---

## Benchmarks (Flask, 83 files)

| Metric | Result |
|--------|--------|
| Full index | **1.0s** → 1,742 chunks, 2,395 call edges |
| Incremental (1 file changed) | **0.59s** |
| `impact url_for` | **111** symbols, instant |

---

## Who it's for

| You | RepoMind helps you |
|-----|-------------------|
| **New hire** | Find where auth/routing/billing live in day one |
| **Maintainer** | Impact maps before risky refactors |
| **OSS contributor** | Trace issues to code without pestering maintainers |
| **Consultant** | Map an unfamiliar codebase in one session |
| **Privacy-conscious teams** | Self-hosted; search/impact work fully offline |

---

## CLI reference

```bash
repomind index [repo]              # build / update index
repomind search <query> [repo]     # hybrid search + graph trace
repomind ask <question> [repo]     # chat (OPENAI_API_KEY)
repomind impact <symbol> [repo]    # blast-radius analysis
repomind docs [repo]               # generate ARCHITECTURE.md
repomind diagram [repo] [-s SYM]   # Mermaid diagrams
repomind issue <number> [repo]     # GitHub issue → code trace
repomind agent <task> [repo]       # plan → edit → verify loop
repomind hook [repo]               # git post-commit auto-reindex
repomind web                       # launch web playground
```

`[repo]` = `.` (current dir) or `https://github.com/owner/name`

---

## Configuration

Copy `.env.example` → `.env` in the project root:

```env
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o          # optional, default gpt-4o
GITHUB_TOKEN=ghp_...         # optional, higher API rate limits for issues
```

**Without any key:** `index`, `search`, `impact`, `diagram`, and skeleton `docs` work offline.

**Optional local embeddings** (consumer GPU):

```bash
pip install -e ".[embeddings]"
repomind index . --embeddings
```

---

## Development

```bash
pip install -e ".[dev,web]"
pytest tests/ -q
```

---

## Roadmap

- [x] GitHub URL ingestion + issue tracing
- [x] Mermaid diagrams + living docs
- [x] Web playground
- [x] Agent multi-step loop with rollback
- [x] Git hook for auto-reindex
- [ ] Agent tab in web UI
- [ ] LSP-grade call resolution (name-based today)
- [ ] More languages

---

## Why stars?

If RepoMind saved you an afternoon of spelunking through a codebase — **star it** so the next developer finds it too.

**[⭐ Star on GitHub](https://github.com/rehanali4790/RepoMind)**

---

## License

MIT — see [LICENSE](LICENSE).
