"""The dispatcher: plan -> assign by role -> execute -> test -> cross-review -> fix loop.

State machine of one subtask::

    todo -> in_progress -> testing -> in_review -> done
                 ^                        |
                 +---- changes_requested <+   (until max_attempts, then failed)

After all subtasks, an integration gate runs the whole test suite; failures
are routed back to the coder (and re-reviewed) until green or out of rounds.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .agents import Agent, parse_blame, parse_plan, parse_review
from .llm import LLMClient
from .store import Board, Subtask
from .tools import Workspace

ROLES = ("planner", "coder", "tester", "writer", "reviewer")


@dataclass
class Team:
    """Maps each role to an LLM backend. One model can play several roles."""

    models: dict[str, LLMClient]

    def __post_init__(self) -> None:
        missing = [r for r in ROLES if r not in self.models]
        if missing:
            raise ValueError(f"team is missing roles: {missing}")

    @classmethod
    def uniform(cls, llm: LLMClient) -> "Team":
        return cls({r: llm for r in ROLES})


@dataclass
class RunResult:
    task_id: int
    status: str
    subtasks: list[Subtask]
    test_output: str
    seconds: float
    files: list[str] = field(default_factory=list)


class Orchestrator:
    def __init__(self, team: Team, workspace: Workspace, board: Board, *, max_attempts: int = 3,
                 max_steps: int = 8, integration_rounds: int = 2,
                 log: Callable[[str], None] | None = None) -> None:
        self.team = team
        self.ws = workspace
        self.board = board
        self.max_attempts = max_attempts
        self.integration_rounds = integration_rounds
        self.log = log or (lambda s: None)
        self.agents = {
            role: Agent(f"{role}", role, team.models[role], board, workspace, max_steps=max_steps)
            for role in ROLES
        }
        # cross-review matrix: who reviews whose work
        self.review_by = {"coder": "reviewer", "tester": "coder", "writer": "reviewer"}

    # ------------------------------------------------------------- helpers
    def _has_tests(self) -> bool:
        return any(f.startswith("tests/") or Path(f).name.startswith("test_") for f in self.ws.files())

    def _gate(self) -> tuple[bool, str]:
        """Automated checks: byte-compile everything, then pytest if tests exist."""
        code, out = self.ws.run("python -m compileall -q .")
        if code != 0:
            return False, "compile errors:\n" + out
        if not self._has_tests():
            return True, "compiled OK (no tests yet)"
        code, out = self.ws.run("python -m pytest -q -p no:cacheprovider")
        return code == 0, out

    @staticmethod
    def _retry_temperature(attempt: int) -> float | None:
        """First try uses the model default; each retry samples hotter (0.4, 0.7, 0.9)."""
        return None if attempt <= 1 else min(0.9, 0.1 + 0.3 * (attempt - 1))

    def _missing_deliverables(self, sub: Subtask, changed: set[str]) -> list[str]:
        """Expected files from the plan that do not exist, plus role-level duties."""
        existing = set(self.ws.files())
        missing = [f for f in sub.files if f.replace("\\", "/").lstrip("/") not in existing]
        if sub.role == "tester" and not any(f.startswith("tests/") or f.rsplit("/", 1)[-1].startswith("test_")
                                            for f in changed):
            missing.append("a test file under tests/")
        return missing

    def _context(self, task: dict, plan: list[Subtask], current: Subtask) -> str:
        board = "\n".join(
            f"{s.seq}. [{s.status}] ({s.role}) {s.title}" + (" <- YOU" if s.id == current.id else "")
            for s in plan
        )
        files = self.ws.files()
        snippets = []
        budget = 9000
        for f in files:
            if not f.endswith((".py", ".md", ".toml", ".txt", ".json")):
                continue
            body = self.ws.read(f)
            if len(body) > budget:
                break
            budget -= len(body)
            snippets.append(f"--- {f} ---\n{body}")
        return (
            f"TEAM TASK: {task['title']}\n{task['description']}\n\n"
            f"PLAN BOARD:\n{board}\n\n"
            f"WORKSPACE FILES: {', '.join(files) or '(empty)'}\n\n"
            + ("CURRENT FILE CONTENTS:\n" + "\n\n".join(snippets) + "\n\n" if snippets else "")
            + f"YOUR SUBTASK #{current.seq}: {current.title}\n{current.detail}\n"
            + (f"Expected files: {', '.join(current.files)}\n" if current.files else "")
        )

    def _changed_contents(self, paths: set[str]) -> str:
        parts = []
        for p in sorted(paths):
            try:
                parts.append(f"--- {p} ---\n{self.ws.read(p)}")
            except Exception:  # deleted or unreadable
                continue
        return "\n\n".join(parts) or "(no files changed)"

    # ------------------------------------------------------------- phases
    def plan(self, task_id: int) -> list[Subtask]:
        task = self.board.task(task_id)
        th = self.board.open_thread(task_id, "Planning")
        prompt = f"Task: {task['title']}\n\n{task['description']}"
        planner = self.agents["planner"]
        last_err = ""
        for _ in range(3):
            reply = planner.ask(prompt + (f"\n\nYour previous answer was invalid: {last_err}. Reply with ONLY the JSON array." if last_err else ""), th)
            try:
                items = parse_plan(reply)
                break
            except (ValueError, json.JSONDecodeError) as exc:
                last_err = str(exc)
        else:
            raise RuntimeError(f"planner failed: {last_err}")
        if not any(i["role"] == "tester" for i in items):
            items.append({"title": "Write and run tests", "role": "tester",
                          "detail": "Write pytest tests in tests/ for all code, then run them.", "files": []})
        for it in items:
            self.board.add_subtask(task_id, it["title"], it["detail"], it["role"], it["files"])
        self.board.post(th, "orchestrator", "Plan accepted:\n" + "\n".join(
            f"{i+1}. ({it['role']}) {it['title']}" for i, it in enumerate(items)), kind="decision")
        self.log(f"plan: {len(items)} subtasks")
        return self.board.subtasks(task_id)

    def execute_subtask(self, task_id: int, sub: Subtask) -> bool:
        task = self.board.task(task_id)
        th = self.board.open_thread(task_id, f"#{sub.seq} {sub.title}", sub.id)
        worker = self.agents[sub.role]
        reviewer = self.agents[self.review_by[sub.role]]
        feedback = ""
        for attempt in range(1, self.max_attempts + 1):
            self.board.update_subtask(sub.id, status="in_progress", attempts=attempt)
            self.log(f"  #{sub.seq} {sub.role} attempt {attempt}: {sub.title}")
            self.ws.changed.clear()
            prompt = self._context(task, self.board.subtasks(task_id), self.board.subtask(sub.id))
            if feedback:
                prompt += f"\nFEEDBACK FROM PREVIOUS ATTEMPT (fix all of it):\n{feedback}\n"
            result = worker.work(prompt, th, temperature=self._retry_temperature(attempt))
            changed = set(self.ws.changed)
            self.board.update_subtask(sub.id, status="testing",
                                      files=sorted(set(self.board.subtask(sub.id).files) | changed))

            ok, out = self._gate()
            self.board.post(th, "ci", f"{'PASS' if ok else 'FAIL'}\n{out}", kind="test")

            # A failing test written by the tester is a bug report for the coder.
            if not ok and sub.role == "tester" and changed:
                ok, out = self._fix_loop(task_id, th, f"Tests written by the tester fail:\n{out}")

            missing = self._missing_deliverables(self.board.subtask(sub.id), changed)
            if missing:
                ok, out = False, f"missing deliverables: {missing}\n{out}"

            self.board.update_subtask(sub.id, status="in_review")
            review_prompt = (
                f"SPECIFICATION (the source of truth):\n{task['title']}\n{task['description']}\n\n"
                f"Subtask by {worker.name}: {sub.title}\n{sub.detail}\n\n"
                f"Author's summary: {result.summary}\n\nFILES CHANGED:\n{self._changed_contents(changed)}\n\n"
                f"AUTOMATED CHECKS: {'PASS' if ok else 'FAIL'}\n{out[-2500:]}"
            )
            verdict, comments = parse_review(reviewer.ask(review_prompt, th, as_role="reviewer"))
            if not changed:
                verdict, comments = "REQUEST_CHANGES", "No files were written. " + comments
            if not ok:
                verdict = "REQUEST_CHANGES"
            self.board.add_review(sub.id, reviewer.name, worker.name, verdict, comments)
            self.log(f"    review by {reviewer.name}: {verdict} | checks {'pass' if ok else 'fail'}")
            if verdict == "APPROVE":
                self.board.update_subtask(sub.id, status="done")
                return True
            feedback = f"Review ({reviewer.name}): {comments}\n\nAutomated checks:\n{out[-2500:]}"
            self.board.update_subtask(sub.id, status="changes_requested")
        self.board.update_subtask(sub.id, status="failed")
        return False

    def _fix_loop(self, task_id: int, thread: int, problem: str, rounds: int | None = None) -> tuple[bool, str]:
        """Triage each failure (code bug or wrong test?) and route it to the right owner, bounded."""
        task = self.board.task(task_id)
        spec = f"SPECIFICATION:\n{task['title']}\n{task['description']}\n\n"
        ok, out = False, problem
        disputed = False
        for rnd in range(1, (rounds or self.max_attempts) + 1):
            py = [f for f in self.ws.files() if f.endswith(".py")]
            tests = [f for f in py if f.startswith("tests/") or f.rsplit("/", 1)[-1].startswith("test_")]
            impl = [f for f in py if f not in tests]
            files = "\n\n".join(f"--- {f} ---\n{self.ws.read(f)}" for f in py)[:12000]
            failure = f"FAILING CHECKS:\n{out[-3000:]}\n\n"

            if disputed and tests:
                blame = "TESTS"
                reason = ("The coder disputes the bug report: it re-submitted the implementation unchanged, "
                          "so the failing tests are likely wrong about the specification.")
            else:
                blame, reason = parse_blame(self.agents["reviewer"].ask(
                    spec + f"FILES:\n{files}\n\n" + failure, thread, as_role="triage"))
            disputed = False
            self.board.post(thread, "orchestrator", f"triage round {rnd}: {blame}\n{reason}", kind="decision")
            self.log(f"    fix round {rnd}: triage says {blame}")

            if blame in ("TESTS", "BOTH") and tests:
                self.agents["tester"].work(
                    spec + f"CURRENT FILES:\n{files}\n\n" + failure + f"TRIAGE: the tests are wrong.\n{reason}\n\n"
                    f"Rewrite {', '.join(tests)} so every test matches the SPECIFICATION exactly. "
                    "Delete tests for behaviour the specification does not define. Run python -m pytest -q.",
                    thread, temperature=self._retry_temperature(rnd))
            if blame in ("CODE", "BOTH") or not tests:
                if blame == "BOTH":
                    ok, out = self._gate()
                    if ok:
                        break
                    failure = f"FAILING CHECKS:\n{out[-3000:]}\n\n"
                self.ws.changed.clear()
                self.agents["coder"].work(
                    spec + f"CURRENT FILES:\n{files}\n\n" + failure + f"TRIAGE: the implementation is wrong.\n{reason}\n\n"
                    f"Implementation files: {', '.join(impl) or '(none)'}. Rewrite the implementation at its exact "
                    "path so it satisfies the SPECIFICATION and the tests pass. Run python -m pytest -q.",
                    thread, temperature=self._retry_temperature(rnd))
                disputed = not any(f in impl for f in self.ws.changed)
                if disputed:
                    self.board.post(thread, "coder", "No change to the implementation: I believe the code "
                                    "matches the specification and the tests are wrong.", kind="dispute")
            ok, out = self._gate()
            self.board.post(thread, "ci", f"{'PASS' if ok else 'FAIL'} (after fix round {rnd})\n{out}", kind="test")
            if ok:
                break
        return ok, out

    def run(self, title: str, description: str) -> RunResult:
        t0 = time.time()
        task_id = self.board.create_task(title, description)
        self.board.set_task_status(task_id, "in_progress")
        self.log(f"task #{task_id}: {title}")
        try:
            subs = self.plan(task_id)
            for sub in subs:
                self.execute_subtask(task_id, self.board.subtask(sub.id))

            th = self.board.open_thread(task_id, "Integration")
            ok, out = self._gate()
            self.board.post(th, "ci", f"{'PASS' if ok else 'FAIL'}\n{out}", kind="test")
            if not ok:
                ok, out = self._fix_loop(task_id, th, out, self.integration_rounds)
            if ok and not self._has_tests():
                self.log("  integration: no tests found -> extra tester subtask")
                sid = self.board.add_subtask(task_id, "Write the missing test suite",
                                             "Write pytest tests in tests/ for every public function.", "tester")
                self.execute_subtask(task_id, self.board.subtask(sid))
                ok, out = self._gate()
                if ok and not self._has_tests():
                    ok, out = False, "no tests were produced"
            all_done = all(s.status == "done" for s in self.board.subtasks(task_id))
            status = "done" if ok and all_done else ("done_with_issues" if ok else "failed")
        except Exception as exc:  # keep the board consistent on crashes
            out, status = f"orchestrator error: {exc!r}", "failed"
            th = self.board.open_thread(task_id, "Error")
            self.board.post(th, "orchestrator", out, kind="error")
        self.board.set_task_status(task_id, status)
        self._export(task_id)
        self.log(f"task #{task_id} finished: {status}")
        return RunResult(task_id, status, self.board.subtasks(task_id), out, time.time() - t0, self.ws.files())

    def _export(self, task_id: int) -> None:
        out_dir = self.ws.root / ".agentforge"
        out_dir.mkdir(exist_ok=True)
        (out_dir / f"task-{task_id}.md").write_text(self.board.transcript_markdown(task_id), encoding="utf-8")
        (out_dir / f"task-{task_id}.json").write_text(
            json.dumps(self.board.snapshot(task_id), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
