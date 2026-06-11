"""Agent: multi-step loop — plan → edit → verify → feed failures back → retry.

Safety model:
- All touched files are snapshotted before the first edit.
- On final failure (or rollback()), originals are restored.
- Verification runs an arbitrary shell command (LLM proposes one, or pass --verify-cmd).
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .engine import Engine, SYSTEM_PROMPT

AGENT_PROMPT = SYSTEM_PROMPT + """

You are now in AGENT mode. Given a task and code context, respond with:
1. PLAN: numbered steps.
2. EDITS: one or more blocks in EXACTLY this format:

<<<EDIT file="relative/path.py">>>
<<<SEARCH>>>
(exact existing lines to replace)
<<<REPLACE>>>
(new lines)
<<<END>>>

Rules:
- SEARCH must match the file content exactly (copy from context).
- Small, surgical edits. New files: use an empty SEARCH block.
- After EDITS, add VERIFY: a one-line shell command to test the change, or 'none'.

If you receive verification FAILURE output, analyze it and respond with
corrective EDITS in the same format (current file contents are provided)."""

EDIT_RE = re.compile(
    r'<<<EDIT file="(?P<file>[^"]+)">>>\s*<<<SEARCH>>>\n(?P<search>.*?)\n?<<<REPLACE>>>\n(?P<replace>.*?)\n?<<<END>>>',
    re.DOTALL,
)


@dataclass
class Edit:
    file: str
    search: str
    replace: str
    applied: bool = False
    error: str | None = None


@dataclass
class Iteration:
    n: int
    plan: str
    edits: list[Edit] = field(default_factory=list)
    verify_cmd: str | None = None
    verify_exit: int | None = None
    verify_output: str = ""


@dataclass
class AgentResult:
    task: str
    iterations: list[Iteration] = field(default_factory=list)
    success: bool = False
    rolled_back: bool = False
    touched_files: list[str] = field(default_factory=list)

    @property
    def plan(self) -> str:
        return self.iterations[0].plan if self.iterations else ""


class Agent:
    def __init__(self, engine: Engine):
        self.engine = engine
        self._snapshots: dict[str, str | None] = {}  # path -> original (None = file didn't exist)

    # ---------- public ----------

    def run(
        self,
        task: str,
        apply: bool = True,
        max_iters: int = 3,
        verify_cmd: str | None = None,
        rollback_on_fail: bool = True,
    ) -> AgentResult:
        eng = self.engine
        eng.ensure_built()
        result = AgentResult(task=task)

        if not eng.llm.available:
            result.iterations.append(
                Iteration(n=0, plan="OPENAI_API_KEY not set — agent requires an LLM.")
            )
            return result

        bundle = eng.retriever.retrieve(task, k=10)
        messages: list[dict] = [
            {
                "role": "user",
                "content": f"Task: {task}\n\nRepository context:\n\n{bundle.to_prompt(max_chars=30000)}",
            }
        ]

        for n in range(1, max_iters + 1):
            raw = eng.llm.ask_messages(AGENT_PROMPT, messages, max_tokens=4000)
            messages.append({"role": "assistant", "content": raw})

            it = Iteration(n=n, plan=self._extract_plan(raw))
            for m in EDIT_RE.finditer(raw):
                it.edits.append(Edit(file=m["file"], search=m["search"], replace=m["replace"]))
            it.verify_cmd = verify_cmd or self._extract_verify(raw)
            result.iterations.append(it)

            if not it.edits and n > 1:
                break  # model proposed nothing further

            if not apply:
                return result  # dry run: show first proposal only

            for e in it.edits:
                self._snapshot(e.file)
                self._apply(e)
                if e.applied and e.file not in result.touched_files:
                    result.touched_files.append(e.file)

            apply_errors = [f"{e.file}: {e.error}" for e in it.edits if e.error]

            if it.verify_cmd:
                it.verify_exit, it.verify_output = self._verify(it.verify_cmd)
            else:
                it.verify_exit = 0 if not apply_errors else 1

            if it.verify_exit == 0 and not apply_errors:
                result.success = True
                eng.build()  # reindex so the semantic model stays current
                return result

            # failure feedback: errors + verify output + current state of touched files
            current = []
            for f in result.touched_files:
                p = eng.repo / f
                if p.exists():
                    current.append(f"--- current {f} ---\n{p.read_text(encoding='utf-8')[:4000]}")
            fb = "VERIFICATION FAILED.\n"
            if apply_errors:
                fb += "Edit application errors:\n" + "\n".join(apply_errors) + "\n"
            fb += (
                f"\nCommand: {it.verify_cmd}\nExit: {it.verify_exit}\n"
                f"Output:\n{it.verify_output[-3000:]}\n\n"
                + "\n\n".join(current)
                + "\n\nProvide corrective EDITS."
            )
            messages.append({"role": "user", "content": fb})

        if rollback_on_fail and not result.success:
            self.rollback()
            result.rolled_back = True
        return result

    def rollback(self) -> None:
        for f, original in self._snapshots.items():
            p = self.engine.repo / f
            if original is None:
                p.unlink(missing_ok=True)
            else:
                p.write_text(original, encoding="utf-8")
        self._snapshots.clear()

    # ---------- internals ----------

    def _snapshot(self, file: str) -> None:
        if file in self._snapshots:
            return
        p = self.engine.repo / file
        self._snapshots[file] = p.read_text(encoding="utf-8") if p.exists() else None

    @staticmethod
    def _extract_plan(raw: str) -> str:
        m = re.search(r"PLAN:(.*?)(?:<<<EDIT|VERIFY:|$)", raw, re.DOTALL)
        return m.group(1).strip() if m else raw[:500]

    @staticmethod
    def _extract_verify(raw: str) -> str | None:
        m = re.search(r"VERIFY:\s*(.+)", raw)
        if not m:
            return None
        cmd = m.group(1).strip().strip("`")
        return None if cmd.lower() == "none" else cmd

    def _apply(self, e: Edit) -> None:
        path = self.engine.repo / e.file
        try:
            if not e.search.strip():  # new file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(e.replace, encoding="utf-8")
                e.applied = True
                return
            content = path.read_text(encoding="utf-8")
            if e.search not in content:
                e.error = "search block not found in file"
                return
            path.write_text(content.replace(e.search, e.replace, 1), encoding="utf-8")
            e.applied = True
        except OSError as ex:
            e.error = str(ex)

    def _verify(self, cmd: str) -> tuple[int, str]:
        import os
        env = dict(os.environ)
        # critical: edits between iterations can have identical size + same-second
        # mtime, making stale .pyc bytecode pass invalidation checks. Disable it.
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # also clear any caches written by pre-agent runs
        for pc in self.engine.repo.rglob("__pycache__"):
            import shutil
            shutil.rmtree(pc, ignore_errors=True)
        try:
            p = subprocess.run(
                cmd, shell=True, cwd=self.engine.repo, env=env,
                capture_output=True, text=True, timeout=300,
            )
            return p.returncode, (p.stdout[-3000:] + "\n" + p.stderr[-3000:])
        except subprocess.TimeoutExpired:
            return 124, "verification timed out (300s)"
