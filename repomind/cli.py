"""RepoMind CLI."""
from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from .agent import Agent
from .engine import Engine
from .github import resolve_repo

app = typer.Typer(name="repomind", help="AI-native codebase understanding.", no_args_is_help=True)
console = Console()


def _engine(repo: str, embeddings: bool = False) -> Engine:
    path = resolve_repo(repo)
    if str(path) != repo:
        console.print(f"[dim]repo: {path}[/]")
    return Engine(path, use_embeddings=embeddings)


@app.command()
def index(
    repo: str = typer.Argument(".", help="Path to repository"),
    force: bool = typer.Option(False, "--force", "-f", help="Full rebuild"),
    embeddings: bool = typer.Option(False, "--embeddings", help="Enable dense embeddings (needs sentence-transformers)"),
):
    """Build or incrementally update the index + code graph."""
    eng = _engine(repo, embeddings)
    with console.status("[bold cyan]Indexing..."):
        stats = eng.build(force=force)
    t = Table(title=f"RepoMind index: {Path(repo).resolve().name}")
    t.add_column("metric"); t.add_column("value")
    t.add_row("files seen", str(stats["files_seen"]))
    t.add_row("files reindexed", str(stats["files_reindexed"]))
    t.add_row("chunks", str(stats["chunks"]))
    t.add_row("graph nodes", str(stats["graph"]["total_nodes"]))
    t.add_row("edges", json.dumps(stats["graph"]["edges"]))
    t.add_row("time", f'{stats["seconds"]}s')
    console.print(t)


@app.command()
def search(
    query: str,
    repo: str = typer.Argument(".", help="Path to repository"),
    k: int = typer.Option(8, "-k"),
):
    """Hybrid search (no LLM needed). Shows the graph expansion trail."""
    eng = _engine(repo)
    bundle = eng.search(query, k=k)
    for it in bundle.items[:k]:
        console.print(
            f"[bold green]{it.chunk.file}[/]:{it.chunk.start_line}-{it.chunk.end_line} "
            f"[dim]{it.chunk.kind}[/] [yellow]{it.chunk.name}[/] "
            f"[dim]score={it.score:.2f} via={it.why}[/]"
        )
    if bundle.trace:
        console.print(Panel("\n".join(bundle.trace), title="graph trace", border_style="cyan"))


@app.command()
def ask(
    question: str,
    repo: str = typer.Argument(".", help="Path to repository"),
):
    """Ask a question. Uses LLM if OPENAI_API_KEY set, else shows retrieved context."""
    eng = _engine(repo)
    with console.status("[bold cyan]Thinking..."):
        res = eng.ask(question)
    if res["trace"]:
        console.print(Panel("\n".join(res["trace"]), title="trace", border_style="cyan"))
    console.print(f"[dim]files: {', '.join(res['files'][:10])}[/]")
    if res["answer"]:
        console.print(Panel(Markdown(res["answer"]), title="RepoMind", border_style="green"))
    else:
        console.print("[yellow]No OPENAI_API_KEY — showing retrieved context instead:[/]")
        for line in res["context_preview"]:
            console.print(f"  {line}")


@app.command()
def impact(
    symbol: str,
    repo: str = typer.Argument(".", help="Path to repository"),
    depth: int = typer.Option(3, "-d"),
):
    """What might break if SYMBOL changes (pure graph, no LLM)."""
    eng = _engine(repo)
    rep = eng.impact(symbol, depth=depth)
    console.print(f"[bold]matches:[/] {rep['matches']}")
    if rep["impacted"]:
        console.print(f"[bold red]potentially impacted ({len(rep['impacted'])}):[/]")
        for x in rep["impacted"][:40]:
            console.print(f"  - {x}")
    else:
        console.print("[green]no inbound dependencies found[/]")


@app.command()
def docs(
    repo: str = typer.Argument(".", help="Path to repository"),
    out: str = typer.Option("ARCHITECTURE.md", "-o"),
):
    """Generate living architecture documentation."""
    eng = _engine(repo)
    with console.status("[bold cyan]Generating docs..."):
        md = eng.generate_docs()
    Path(repo, out).write_text(md, encoding="utf-8")
    console.print(f"[green]wrote {out}[/]")
    console.print(Markdown(md[:3000]))


@app.command()
def agent(
    task: str,
    repo: str = typer.Argument(".", help="Path or GitHub URL"),
    apply: bool = typer.Option(False, "--apply", help="Apply edits (else dry-run first proposal)"),
    max_iters: int = typer.Option(3, "--max-iters", "-n", help="Max edit→verify→retry cycles"),
    verify_cmd: str = typer.Option(None, "--verify-cmd", help="Override verification command (e.g. 'pytest -q')"),
    keep_on_fail: bool = typer.Option(False, "--keep-on-fail", help="Don't roll back failed edits"),
):
    """Give RepoMind a task: plan → edit → test → retry until green (requires OPENAI_API_KEY)."""
    eng = _engine(repo)
    ag = Agent(eng)
    with console.status("[bold cyan]Agent working..."):
        res = ag.run(
            task, apply=apply, max_iters=max_iters,
            verify_cmd=verify_cmd, rollback_on_fail=not keep_on_fail,
        )
    for it in res.iterations:
        console.print(Panel(it.plan[:1200], title=f"iteration {it.n} — plan", border_style="cyan"))
        for e in it.edits:
            status = "[green]applied[/]" if e.applied else (f"[red]{e.error}[/]" if e.error else "[yellow]proposed[/]")
            console.print(f"  {status} {e.file}")
        if it.verify_cmd:
            color = "green" if it.verify_exit == 0 else "red"
            console.print(f"  [bold]verify[/] `{it.verify_cmd}` → [{color}]exit {it.verify_exit}[/]")
            if it.verify_exit != 0 and it.verify_output:
                console.print(Panel(it.verify_output[-1200:], border_style="red"))
    if res.success:
        console.print(f"[bold green]✓ success[/] in {len(res.iterations)} iteration(s) — touched: {', '.join(res.touched_files)}")
    elif res.rolled_back:
        console.print("[bold red]✗ failed — all edits rolled back[/]")
    elif apply:
        console.print("[bold yellow]✗ failed — edits kept (--keep-on-fail)[/]")


@app.command()
def diagram(
    repo: str = typer.Argument(".", help="Path or GitHub URL"),
    symbol: str = typer.Option(None, "--symbol", "-s", help="Call graph around a symbol instead of module view"),
    out: str = typer.Option(None, "-o", help="Write mermaid markdown to file"),
):
    """Generate Mermaid architecture / call diagrams from the code graph."""
    from .diagrams import call_diagram, module_diagram, wrap_markdown
    eng = _engine(repo)
    eng.ensure_built()
    if symbol:
        mmd = call_diagram(eng.graph, symbol)
        title = f"Call graph: {symbol}"
    else:
        mmd = module_diagram(eng.graph)
        title = "Module dependencies"
    md = wrap_markdown(title, mmd)
    if out:
        Path(eng.repo, out).write_text(md, encoding="utf-8")
        console.print(f"[green]wrote {out}[/] (renders on GitHub / mermaid.live)")
    console.print(md)


@app.command()
def issue(
    number: int,
    repo: str = typer.Argument(".", help="Path or GitHub URL"),
    gh: str = typer.Option(None, "--gh", help="owner/name override if origin isn't GitHub"),
):
    """Locate the code behind a GitHub issue: fetch #N, trace through the codebase."""
    from .github import fetch_issue, issue_to_query, origin_slug, parse_github_url
    import os

    slug = parse_github_url(repo) or (tuple(gh.split("/")) if gh else None)
    eng = _engine(repo)
    if slug is None:
        slug = origin_slug(eng.repo)
    if slug is None:
        console.print("[red]Can't determine GitHub repo — pass --gh owner/name[/]")
        raise typer.Exit(1)

    with console.status(f"[bold cyan]Fetching issue #{number} from {slug[0]}/{slug[1]}..."):
        try:
            iss = fetch_issue(slug[0], slug[1], number, token=os.environ.get("GITHUB_TOKEN"))
        except Exception as e:
            msg = str(e)
            if "403" in msg or "rate limit" in msg.lower():
                console.print("[red]GitHub API rate limit hit.[/] Set GITHUB_TOKEN for 5,000 req/hr:\n  export GITHUB_TOKEN=ghp_...")
            elif "404" in msg:
                console.print(f"[red]Issue #{number} not found in {slug[0]}/{slug[1]}[/]")
            else:
                console.print(f"[red]Failed to fetch issue: {msg[:200]}[/]")
            raise typer.Exit(1)
    console.print(Panel(
        f"[bold]{iss['title']}[/]\n[dim]{iss['state']} | labels: {', '.join(iss['labels']) or '-'}[/]\n\n{iss['body'][:500]}",
        title=f"issue #{number}", border_style="yellow",
    ))

    query = issue_to_query(iss)
    console.print(f"[dim]query: {query[:120]}[/]")
    eng.ensure_built()
    bundle = eng.retriever.retrieve(query, k=10)
    console.print(f"\n[bold]traced through {len(bundle.files())} files:[/]")
    for it in bundle.items[:12]:
        c = it.chunk
        console.print(
            f"  [green]{c.file}[/]:{c.start_line}-{c.end_line} "
            f"[yellow]{c.name}[/] [dim]{c.kind} via={it.why}[/]"
        )
    if bundle.trace:
        console.print(Panel("\n".join(bundle.trace), title="graph trace", border_style="cyan"))

    if eng.llm.available:
        user = (
            f"GitHub issue #{number}: {iss['title']}\n\n{iss['body'][:3000]}\n\n"
            f"Repository context:\n\n{bundle.to_prompt()}\n\n"
            "Pinpoint the most likely location(s) of this issue and explain why."
        )
        from .engine import SYSTEM_PROMPT
        with console.status("[bold cyan]Analyzing..."):
            ans = eng.llm.ask(SYSTEM_PROMPT, user)
        console.print(Panel(Markdown(ans), title="RepoMind analysis", border_style="green"))


HOOK_SCRIPT = """#!/bin/sh
# RepoMind: incremental reindex after each commit
repomind index . >/dev/null 2>&1 || python3 -m repomind.cli index . >/dev/null 2>&1 &
"""


@app.command()
def hook(
    repo: str = typer.Argument(".", help="Path to repository"),
    remove: bool = typer.Option(False, "--remove"),
):
    """Install a git post-commit hook for automatic incremental reindexing."""
    hook_path = Path(repo).resolve() / ".git" / "hooks" / "post-commit"
    if remove:
        if hook_path.exists():
            hook_path.unlink()
            console.print("[green]hook removed[/]")
        return
    if not hook_path.parent.exists():
        console.print("[red]not a git repository[/]")
        raise typer.Exit(1)
    hook_path.write_text(HOOK_SCRIPT, encoding="utf-8")
    hook_path.chmod(0o755)
    console.print(f"[green]installed {hook_path}[/] — index now updates on every commit")


@app.command()
def web(
    host: str = typer.Option("127.0.0.1", "--host", "-h"),
    port: int = typer.Option(8765, "--port", "-p"),
    reload: bool = typer.Option(False, "--reload"),
):
    """Launch the interactive web playground."""
    try:
        import uvicorn
    except ImportError:
        console.print("[red]Web UI requires: pip install -e \".[web]\"[/]")
        raise typer.Exit(1)
    console.print(f"[bold cyan]RepoMind playground[/] at http://{host}:{port}")
    uvicorn.run("repomind.web.server:app", host=host, port=port, reload=reload)


@app.command()
def chat(repo: str = typer.Argument(".", help="Path to repository")):
    """Interactive chat session."""
    eng = _engine(repo)
    eng.ensure_built()
    console.print("[bold cyan]RepoMind chat[/] — ctrl-c to exit")
    while True:
        try:
            q = console.input("[bold]> [/]")
        except (KeyboardInterrupt, EOFError):
            break
        if not q.strip():
            continue
        res = eng.ask(q)
        if res["answer"]:
            console.print(Panel(Markdown(res["answer"]), border_style="green"))
        else:
            for line in res["context_preview"]:
                console.print(f"  {line}")


if __name__ == "__main__":
    app()
