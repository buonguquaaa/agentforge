"""Role-specialised agents.

An :class:`Agent` is a role prompt + an LLM backend + a tool loop. Each turn
the agent sees the conversation so far, replies, the tags in its reply are
executed against the shared workspace and the observations are fed back,
until it emits ``<done>`` or runs out of steps. Every turn is logged to the
subtask's thread on the :class:`~agentforge.store.Board`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .llm import LLMClient
from .store import Board
from .tools import Workspace, execute, parse_actions

TOOL_GUIDE = """You work inside a shared project workspace. Act ONLY through these tags:
<write_file path="FILE_PATH">
full file content (no markdown fences)
</write_file>
<read_file path="FILE_PATH"/>
<list_files/>
<run>python -m pytest -q</run>
<done>one-line summary of what you delivered</done>
Rules: always write COMPLETE files, never diffs or placeholders. Use the real file paths from
the plan or the workspace listing in place of FILE_PATH. When a file already holds other functions,
rewrite it with ALL of them kept. The workspace root and src/ are on PYTHONPATH, so tests import
modules by name (e.g. `from textkit import slugify` for textkit.py or src/textkit.py).
Only python/pytest/node/ruff commands may be run. Finish with <done> once your part works."""

ROLE_PROMPTS = {
    "planner": """You are the Planner (tech lead) of an autonomous software team.
Split the user's task into 2-6 small, ordered subtasks and assign each to exactly one role:
- "coder": writes implementation code
- "tester": writes pytest tests for code that already exists
- "writer": writes README / documentation
Reply with ONLY a JSON array, no prose, e.g.
[{"title": "Implement parser", "role": "coder", "detail": "Create src/parser.py with parse(text) -> list ...", "files": ["src/parser.py"]}]
Name exact file paths and function signatures in "detail" so teammates agree on interfaces.
If the task names file paths, use EXACTLY those paths (do not move files into src/ or elsewhere).
Prefer one coder subtask per module rather than one per function.
Always include at least one "tester" subtask after the coder subtasks.""",
    "coder": """You are the Coder, a senior Python engineer. Implement exactly the subtask you are given,
matching the file paths and function signatures in the plan. Prefer the standard library.
Write clean, typed, documented code. Run it or its tests to check it before you finish.""",
    "tester": """You are the Tester (QA engineer). Write focused pytest tests in tests/ for the
code that already exists in the workspace: read the source first, cover normal cases, edge cases
and errors. Every expected value must come from the specification: copy its examples verbatim and
derive others by applying its rules step by step. Never invent behaviour the spec does not state
(no extra parameters, no extra exceptions); if unsure what the spec implies, leave that case out.
Then run `python -m pytest -q`. If a test fails because the CODE is wrong, do not
weaken the test: finish with <done> and describe the bug precisely so the coder can fix it.""",
    "writer": """You are the Technical Writer. Read the code and write clear, accurate Markdown
documentation (usage examples that actually match the code). Do not invent features.""",
    "reviewer": """You are the Reviewer, a strict staff engineer doing cross-review of a teammate's work.
Check correctness, matching the plan's interfaces, edge cases, readability and test results.
Reply in this exact format:
VERDICT: APPROVE or REQUEST_CHANGES
COMMENTS:
- concrete, actionable point
Judge the work ONLY against the SPECIFICATION you are given: check each required behaviour and
example against the code. Never ask for behaviour the specification does not require, and never
ask to remove behaviour it does require. Only request changes for real defects, not style.""",
    "triage": """You are the Triage lead. Tests are failing and you must decide WHO fixes it.
Compare every failing assertion with the SPECIFICATION, which is the only source of truth:
- the implementation violates the specification -> CODE
- the test expects something the specification does not say (or contradicts it) -> TESTS
- both -> BOTH
Reply in this exact format:
BLAME: CODE or TESTS or BOTH
REASON:
- failing test name: what the spec actually requires, and which side is wrong""",
}


@dataclass
class TurnResult:
    summary: str
    finished: bool
    transcript: list[dict] = field(default_factory=list)


class Agent:
    def __init__(self, name: str, role: str, llm: LLMClient, board: Board, workspace: Workspace,
                 max_steps: int = 8) -> None:
        self.name = name
        self.role = role
        self.llm = llm
        self.board = board
        self.ws = workspace
        self.max_steps = max_steps

    @property
    def system_prompt(self) -> str:
        base = ROLE_PROMPTS[self.role]
        if self.role in ("coder", "tester", "writer"):
            base += "\n\n" + TOOL_GUIDE
        return base

    def ask(self, prompt: str, thread_id: int, as_role: str | None = None) -> str:
        """Single-shot call (planner / reviewer): no tool loop.

        ``as_role`` lets an agent wear another hat, e.g. the coder peer-reviewing
        the tester's work with the reviewer checklist.
        """
        system = self.system_prompt
        if as_role and as_role != self.role:
            system = ROLE_PROMPTS[as_role] + f"\n(You are the team's {self.role}, acting as {as_role} for a peer.)"
        self.board.post(thread_id, "orchestrator", prompt, kind="prompt", recipient=self.name)
        reply = self.llm.complete([
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ])
        self.board.post(thread_id, self.name, reply, kind="reply")
        return reply

    def _permission_error(self, act) -> str | None:
        """Role-based write permissions: testers write tests, writers write docs."""
        if act.tool != "write_file":
            return None
        path = act.args["path"].replace("\\", "/").lstrip("/")
        name = path.rsplit("/", 1)[-1]
        if self.role == "tester" and not (path.startswith("tests/") or name.startswith("test_")
                                          or name == "conftest.py"):
            return ("denied: the tester may only write test files (tests/...). If the code is wrong, "
                    "keep the failing test and describe the bug in <done>; the coder will fix it.")
        if self.role == "writer" and not name.lower().endswith((".md", ".rst", ".txt")):
            return "denied: the writer may only write documentation files (.md/.rst/.txt)."
        return None

    def work(self, prompt: str, thread_id: int, temperature: float | None = None) -> TurnResult:
        """Tool loop: reply -> execute tags -> observe -> repeat.

        ``temperature`` overrides the model default; the orchestrator raises it on
        retries so a stuck model explores a different answer instead of repeating itself.
        """
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": prompt},
        ]
        self.board.post(thread_id, "orchestrator", prompt, kind="assignment", recipient=self.name)
        for step in range(1, self.max_steps + 1):
            reply = self.llm.complete(messages, temperature=temperature)
            messages.append({"role": "assistant", "content": reply})
            self.board.post(thread_id, self.name, reply, kind="turn")
            actions = parse_actions(reply)
            if not actions and "<write_file" in reply and "</write_file>" not in reply:
                nudge = ("Your reply was cut off before </write_file> (too long or repetitive), so NOTHING "
                         "was saved. Write a shorter file: a few focused test cases per function, no "
                         "repeated patterns, then close the tag.")
                messages.append({"role": "user", "content": nudge})
                self.board.post(thread_id, "orchestrator", nudge, kind="nudge", recipient=self.name)
                continue
            if not actions:
                nudge = ("No tool tags found, nothing was saved. Wrap each file in "
                         '<write_file path="the/real/path.py"> ... </write_file>, run tests with '
                         "<run>python -m pytest -q</run>, and finish with <done>summary</done>.")
                messages.append({"role": "user", "content": nudge})
                self.board.post(thread_id, "orchestrator", nudge, kind="nudge", recipient=self.name)
                continue
            observations = []
            done_summary = None
            for act in actions:
                if act.tool == "done":
                    done_summary = act.args["summary"]
                    continue
                denied = self._permission_error(act)
                result = denied or execute(self.ws, act)
                label = act.args.get("path") or act.args.get("command") or ""
                observations.append(f"[{act.tool} {label}]\n{result}")
                self.board.post(thread_id, "tool", f"{act.tool} {label}\n{result}", kind="observation")
            if done_summary is not None:
                return TurnResult(done_summary, True, messages)
            messages.append({"role": "user", "content": "Observations:\n\n" + "\n\n".join(observations)
                             + "\n\nContinue. When your part works, reply with <done>summary</done>."})
        return TurnResult("ran out of steps", False, messages)


# ------------------------------------------------------------ parsing helpers
_JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
VALID_ROLES = {"coder", "tester", "writer"}


def parse_plan(text: str) -> list[dict]:
    m = _JSON_ARRAY_RE.search(text)
    if not m:
        raise ValueError("planner did not return a JSON array")
    raw = m.group(0)
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        items = json.loads(re.sub(r",\s*([\]}])", r"\1", raw))  # trailing commas
    plan = []
    for it in items:
        if not isinstance(it, dict) or "title" not in it:
            continue
        role = str(it.get("role", "coder")).lower().strip()
        role = {"qa": "tester", "test": "tester", "developer": "coder", "docs": "writer"}.get(role, role)
        if role not in VALID_ROLES:
            role = "coder"
        files = it.get("files") or []
        plan.append({
            "title": str(it["title"])[:200],
            "role": role,
            "detail": str(it.get("detail", it["title"])),
            "files": [str(f) for f in files] if isinstance(files, list) else [],
        })
    if not plan:
        raise ValueError("plan is empty")
    return merge_plan(plan)


def merge_plan(plan: list[dict]) -> list[dict]:
    """Merge adjacent subtasks of the same role that target the same files.

    Small planners often emit one subtask per function ("add slugify", "add
    word_count"...) that all rewrite the same module; merging them avoids
    agents clobbering each other's work and saves review rounds.
    """
    merged: list[dict] = []
    for item in plan:
        prev = merged[-1] if merged else None
        if prev and prev["role"] == item["role"] and item["files"] and set(item["files"]) == set(prev["files"]):
            prev["title"] = f"{prev['title']} + {item['title']}"[:200]
            prev["detail"] = f"{prev['detail']}\n{item['detail']}"
        else:
            merged.append(dict(item))
    return merged


_BLAME_RE = re.compile(r"BLAME\s*[:\-]?\s*\**\s*(CODE|TESTS?|BOTH)", re.IGNORECASE)


def parse_blame(text: str) -> tuple[str, str]:
    m = _BLAME_RE.search(text)
    blame = m.group(1).upper() if m else "CODE"
    blame = "TESTS" if blame == "TEST" else blame
    reason = text.split("REASON:", 1)[1].strip() if "REASON:" in text else text.strip()
    return blame, reason


_VERDICT_RE = re.compile(r"VERDICT\s*[:\-]?\s*\**\s*(APPROVE|REQUEST[_ ]CHANGES)", re.IGNORECASE)


def parse_review(text: str) -> tuple[str, str]:
    m = _VERDICT_RE.search(text)
    if m:
        verdict = "APPROVE" if m.group(1).upper().startswith("APPROVE") else "REQUEST_CHANGES"
    else:
        verdict = "REQUEST_CHANGES" if re.search(r"request[_ ]changes|reject", text, re.I) else "APPROVE"
    comments = text.split("COMMENTS:", 1)[1].strip() if "COMMENTS:" in text else text.strip()
    return verdict, comments
