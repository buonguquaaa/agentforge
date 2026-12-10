"""Command line entry point.

    agentforge run "Build a slugify library" --config team.toml --workspace work/slugify
    agentforge serve --db work/slugify/.agentforge/board.db
    agentforge transcript --db ... --task 1
    agentforge ping --config team.toml
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from .config import load_team
from .dashboard import serve
from .orchestrator import Orchestrator
from .store import Board
from .tools import Workspace


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def cmd_run(a: argparse.Namespace) -> int:
    team, opts = load_team(a.config)
    ws = Workspace(Path(a.workspace), timeout=float(opts.get("command_timeout", 120)))
    board = Board(a.db or ws.root / ".agentforge" / "board.db")
    description = Path(a.file).read_text(encoding="utf-8") if a.file else a.task
    title = a.title or description.strip().splitlines()[0][:80]
    if a.dashboard:
        srv = serve(board, port=a.port)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        _log(f"dashboard: http://127.0.0.1:{a.port}")
    orch = Orchestrator(team, ws, board,
                        max_attempts=int(opts.get("max_attempts", 3)),
                        max_steps=int(opts.get("max_steps", 8)),
                        integration_rounds=int(opts.get("integration_rounds", 2)),
                        log=_log)
    res = orch.run(title, description)
    _log(f"status={res.status} in {res.seconds:.0f}s; files: {', '.join(res.files)}")
    _log(f"transcript: {ws.root / '.agentforge' / f'task-{res.task_id}.md'}")
    if a.dashboard and a.keep_serving:
        _log("dashboard still running, Ctrl+C to quit")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0 if res.status == "done" else 1


def cmd_serve(a: argparse.Namespace) -> int:
    srv = serve(Board(a.db), port=a.port)
    _log(f"dashboard: http://127.0.0.1:{a.port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_transcript(a: argparse.Namespace) -> int:
    sys.stdout.write(Board(a.db).transcript_markdown(a.task))
    return 0


def cmd_stats(a: argparse.Namespace) -> int:
    board = Board(a.db)
    ids = [a.task] if a.task else [t["id"] for t in board.tasks()]
    for tid in ids:
        for k, v in board.stats(tid).items():
            print(f"{k:<18} {v}")
        print()
    return 0


def cmd_ping(a: argparse.Namespace) -> int:
    team, _ = load_team(a.config)
    seen = set()
    rc = 0
    for role, llm in team.models.items():
        if id(llm) in seen:
            continue
        seen.add(id(llm))
        t0 = time.time()
        try:
            out = llm.complete([{"role": "user", "content": "Reply with the single word: pong"}])
            _log(f"{llm.name:<20} ok ({time.time()-t0:.1f}s): {out[:40]!r}")
        except Exception as exc:
            rc = 1
            _log(f"{llm.name:<20} FAILED: {exc}")
    return rc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agentforge", description="Autonomous multi-agent software team")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="give the team a task")
    r.add_argument("task", nargs="?", default="", help="task description")
    r.add_argument("-f", "--file", help="read the task description from a file")
    r.add_argument("--title")
    r.add_argument("-c", "--config", default="team.toml")
    r.add_argument("-w", "--workspace", default="workspace")
    r.add_argument("--db")
    r.add_argument("--dashboard", action="store_true")
    r.add_argument("--keep-serving", action="store_true")
    r.add_argument("--port", type=int, default=8765)
    r.set_defaults(fn=cmd_run)

    s = sub.add_parser("serve", help="open the dashboard for an existing board")
    s.add_argument("--db", required=True)
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(fn=cmd_serve)

    t = sub.add_parser("transcript", help="print a task's threads as Markdown")
    t.add_argument("--db", required=True)
    t.add_argument("--task", type=int, required=True)
    t.set_defaults(fn=cmd_transcript)

    st = sub.add_parser("stats", help="summarise a run: attempts, reviews, CI runs")
    st.add_argument("--db", required=True)
    st.add_argument("--task", type=int)
    st.set_defaults(fn=cmd_stats)

    g = sub.add_parser("ping", help="check every configured model answers")
    g.add_argument("-c", "--config", default="team.toml")
    g.set_defaults(fn=cmd_ping)

    a = p.parse_args(argv)
    if a.cmd == "run" and not (a.task or a.file):
        p.error("give a task or --file")
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
