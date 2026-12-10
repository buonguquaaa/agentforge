"""Shared workspace + the tools agents may call.

Agents act by emitting tags in their reply. Tags were chosen over JSON
function-calling because small local models (3B-7B) produce them far more
reliably and file bodies need no escaping::

    <write_file path="src/calc.py">
    def add(a, b):
        return a + b
    </write_file>
    <read_file path="src/calc.py"/>
    <list_files/>
    <run>python -m pytest -q</run>
    <done>short summary of what I did</done>

A fenced block whose first line is ``# file: path`` is also accepted as a
write, because models love Markdown.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_COMMANDS = {"python", "python3", "py", "pytest", "node", "ruff"}
MAX_OUTPUT = 6000
PLACEHOLDER_PATHS = {"relative/path.py", "path/to/file.py", "mypkg/utils.py", "FILE_PATH", "the/real/path.py"}


class WorkspaceError(Exception):
    pass


@dataclass
class Workspace:
    root: Path
    timeout: float = 120.0
    changed: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str) -> Path:
        rel = rel.strip().strip("\"'").replace("\\", "/").lstrip("/")
        if not rel or rel.startswith(".."):
            raise WorkspaceError(f"invalid path: {rel!r}")
        if rel in PLACEHOLDER_PATHS:
            known = ", ".join(self.files()) or "(none yet: use the path named in your subtask)"
            raise WorkspaceError(f"{rel!r} is a placeholder from the instructions. Use a real path; existing files: {known}")
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise WorkspaceError(f"path escapes workspace: {rel!r}")
        return p

    def write(self, rel: str, content: str) -> str:
        p = self.resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        content = content.strip("\n") + "\n"
        key = p.relative_to(self.root).as_posix()
        if p.is_file() and p.read_text(encoding="utf-8", errors="replace") == content:
            return (f"WARNING: {key} is IDENTICAL to the previous version, nothing changed. "
                    "If checks were failing, you must actually change the code.")
        p.write_text(content, encoding="utf-8")
        self.changed.add(key)
        return f"wrote {key} ({len(content.splitlines())} lines)"

    def read(self, rel: str) -> str:
        p = self.resolve(rel)
        if not p.is_file():
            raise WorkspaceError(f"no such file: {rel}")
        text = p.read_text(encoding="utf-8", errors="replace")
        return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n...(truncated)"

    def files(self) -> list[str]:
        out = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file() and not any(part.startswith((".", "__pycache__")) for part in p.relative_to(self.root).parts):
                out.append(p.relative_to(self.root).as_posix())
        return out

    def run(self, command: str) -> tuple[int, str]:
        try:
            argv = shlex.split(command, posix=True)
        except ValueError as exc:
            return 2, f"cannot parse command: {exc}"
        if not argv:
            return 2, "empty command"
        exe = Path(argv[0]).name.lower().removesuffix(".exe")
        if exe not in ALLOWED_COMMANDS:
            return 126, f"command {argv[0]!r} not allowed; allowed: {sorted(ALLOWED_COMMANDS)}"
        if exe in {"python", "python3", "py"}:
            argv[0] = sys.executable
        elif exe == "pytest":
            argv = [sys.executable, "-m", "pytest", *argv[1:]]
        pypath = os.pathsep.join([str(self.root), str(self.root / "src"), os.environ.get("PYTHONPATH", "")])
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": pypath}
        try:
            proc = subprocess.run(
                argv, cwd=self.root, capture_output=True, text=True,
                timeout=self.timeout, env=env, encoding="utf-8", errors="replace",
            )
        except subprocess.TimeoutExpired:
            return 124, f"timed out after {self.timeout}s"
        except OSError as exc:
            return 127, str(exc)
        out = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
        if len(out) > MAX_OUTPUT:
            out = out[:1500] + "\n...(snip)...\n" + out[-(MAX_OUTPUT - 1500):]
        return proc.returncode, out


# ---------------------------------------------------------------- parsing
@dataclass
class Action:
    tool: str
    args: dict


_WRITE_RE = re.compile(r"<write_file\s+path\s*=\s*[\"']?([^\"'>\s]+)[\"']?\s*>\n?(.*?)</write_file>", re.DOTALL)
_READ_RE = re.compile(r"<read_file\s+path\s*=\s*[\"']?([^\"'>\s/]+(?:/[^\"'>\s/]+)*)[\"']?\s*/?>")
_LIST_RE = re.compile(r"<list_files\s*/?>")
_RUN_RE = re.compile(r"<run>(.*?)</run>", re.DOTALL)
_DONE_RE = re.compile(r"<done>(.*?)</done>", re.DOTALL)
# ```python\n# file: pkg/m.py   or   ```python\n# pkg/m.py   or   // src/app.js
_FENCE_RE = re.compile(
    r"```[\w+-]*\n\s*(?:#|//)\s*(?:file(?:name)?\s*:\s*)?([\w./-]+\.[A-Za-z0-9]{1,5})\s*\n(.*?)```", re.DOTALL)
_INNER_FENCE_RE = re.compile(r"^\s*```[\w+-]*\n(.*?)\n```\s*$", re.DOTALL)


def _unfence(body: str) -> str:
    m = _INNER_FENCE_RE.match(body)
    return m.group(1) if m else body


def parse_actions(text: str) -> list[Action]:
    """Extract actions in the order they appear in ``text``."""
    found: list[tuple[int, Action]] = []
    spans: list[tuple[int, int]] = []
    for m in _WRITE_RE.finditer(text):
        found.append((m.start(), Action("write_file", {"path": m.group(1), "content": _unfence(m.group(2))})))
        spans.append(m.span())

    def inside(pos: int) -> bool:
        return any(a <= pos < b for a, b in spans)

    for m in _FENCE_RE.finditer(text):
        if not inside(m.start()):
            found.append((m.start(), Action("write_file", {"path": m.group(1), "content": m.group(2)})))
            spans.append(m.span())
    for m in _READ_RE.finditer(text):
        if not inside(m.start()):
            found.append((m.start(), Action("read_file", {"path": m.group(1)})))
    for m in _LIST_RE.finditer(text):
        if not inside(m.start()):
            found.append((m.start(), Action("list_files", {})))
    for m in _RUN_RE.finditer(text):
        if not inside(m.start()):
            found.append((m.start(), Action("run", {"command": m.group(1).strip()})))
    for m in _DONE_RE.finditer(text):
        if not inside(m.start()):
            found.append((m.start(), Action("done", {"summary": m.group(1).strip()})))
    found.sort(key=lambda x: x[0])
    return [a for _, a in found]


def execute(ws: Workspace, action: Action) -> str:
    try:
        if action.tool == "write_file":
            return ws.write(action.args["path"], action.args["content"])
        if action.tool == "read_file":
            return ws.read(action.args["path"])
        if action.tool == "list_files":
            return "\n".join(ws.files()) or "(workspace is empty)"
        if action.tool == "run":
            code, out = ws.run(action.args["command"])
            return f"exit code {code}\n{out}"
        if action.tool == "done":
            return "ok"
    except WorkspaceError as exc:
        return f"error: {exc}"
    return f"error: unknown tool {action.tool}"
