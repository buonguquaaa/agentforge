# AgentForge

[![ci](https://github.com/buonguquaaa/agentforge/actions/workflows/ci.yml/badge.svg)](https://github.com/buonguquaaa/agentforge/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![deps](https://img.shields.io/badge/runtime%20deps-0-brightgreen)
![license](https://img.shields.io/badge/license-MIT-green)

**An autonomous, role-specialised multi-agent software team that runs on a 4 GB laptop GPU.**

You give it a task. A Planner splits the work and assigns it by role, a Coder and a Tester
build in a shared workspace and run real code, teammates review each other's work, and failures
loop back to the right person until the automated checks pass. Every message, tool call, test
run and review is kept in a threaded, queryable audit log. It is not a 1-on-1 chatbot.

![dashboard](docs/dashboard.jpg)

## Features

| Requirement | How AgentForge does it |
|---|---|
| **Task assignment in a shared workspace** | The Planner returns a JSON plan. Each subtask gets a role (`coder`, `tester`, `writer`), exact file paths and interfaces. All agents read and write one sandboxed `Workspace`, so path traversal outside it is blocked. |
| **Threaded, persisted communication** | A SQLite `Board` holds tasks, subtasks, threads, messages and reviews. Each subtask has its own thread. Runs export to Markdown and JSON transcripts, and a live web dashboard shows them. |
| **Agents run code, files and tools** | Agents act through `<write_file>`, `<read_file>`, `<list_files>`, `<run>` and `<done>` tags. Commands run against an allowlist (`python`, `pytest`, `node`, `ruff`) with timeouts and capped output. |
| **Cross-review** | A review matrix: the Reviewer reviews the Coder, and the **Coder peer-reviews the Tester**. Reviewers see the changed files and the CI output and return `APPROVE` or `REQUEST_CHANGES` with actionable comments. |
| **Test → fix → re-test until done** | A CI gate (compile + pytest) runs after every subtask. Rejected work goes back to its author with the feedback. A failing test is turned into a bug report for the Coder. A final integration gate re-runs the full suite. |
| **Any model, local or cloud** | One OpenAI-compatible client covers Ollama, the 9router gateway, DeepSeek (V3/R1), Kimi (Moonshot), OpenRouter, vLLM and LM Studio. You can map **each role to a different model**. `<think>` blocks from reasoning models are stripped. |
| **Zero runtime dependencies** | Standard library only: `urllib`, `sqlite3`, `http.server`, `tomllib`, `subprocess`. |

## Architecture

```mermaid
flowchart LR
    U([User task]) --> P[Planner]
    P -- JSON plan --> B[(Board<br/>SQLite: tasks, subtasks,<br/>threads, messages, reviews)]
    B --> O{Orchestrator}
    O -- assign by role --> C[Coder]
    O -- assign by role --> T[Tester]
    O -- assign by role --> W[Writer]
    C & T & W -- tags --> WS[[Shared Workspace<br/>write/read/run]]
    WS --> G[CI gate<br/>compileall + pytest]
    G --> R[Cross-review<br/>Reviewer→Coder, Coder→Tester]
    R -- REQUEST_CHANGES + feedback --> O
    G -- failing tests = bug report --> C
    R -- APPROVE --> I[Integration gate]
    I --> D([done + transcript])
    O -. every turn logged .-> B
    B --> UI[Live dashboard]
```

Subtask state machine:

```
todo → in_progress → testing → in_review → done
            ↑                       │
            └── changes_requested ←─┘   (max_attempts, then failed)
```

## Quick start

```bash
git clone https://github.com/buonguquaaa/agentforge && cd agentforge
pip install -e .[dev]

# 1. No GPU or API key needed: the full loop with a scripted LLM
python examples/offline_demo.py
agentforge serve --db runs/offline/.agentforge/board.db      # http://127.0.0.1:8765

# 2. Fully local team on Ollama
ollama pull qwen2.5-coder:3b
agentforge ping -c configs/team.local.toml
agentforge run -f examples/tasks/textkit.md -c configs/team.local.toml -w runs/textkit --dashboard

# 3. Hybrid team: DeepSeek plans and reviews, Kimi tests, the local model codes
export DEEPSEEK_API_KEY=... MOONSHOT_API_KEY=...
agentforge run "Build a CLI todo app with JSON storage" -c configs/team.hybrid.toml -w runs/todo
```

### Configuring the team (`team.toml`)

```toml
[models.local-coder]
base_url = "http://localhost:11434/v1"     # Ollama
model = "qwen2.5-coder:3b"

[models.deepseek]
base_url = "https://api.deepseek.com/v1"
model = "deepseek-reasoner"                # DeepSeek-R1
api_key_env = "DEEPSEEK_API_KEY"

[models.router]                              # 9router: one local endpoint, many providers, auto-fallback
base_url = "http://localhost:20128/v1"
model = "<model id from the 9router dashboard>"

[roles]
planner  = "deepseek"
coder    = "local-coder"
tester   = "local-coder"
writer   = "local-coder"
reviewer = "deepseek"
```

## Real run on a laptop (RTX 2050, 4 GB VRAM)

RESULTS_PLACEHOLDER

## Design notes

- **Why tags instead of JSON function calling?** Models with 3B–7B parameters often break JSON escaping when a
  file body is put inside a string. XML-style tags need no escaping. The parser also accepts
  Markdown fences with a `# file:` header, strips stray fences inside file bodies, and ignores
  tags that appear *inside* a file being written (see `tests/test_tools.py`).
- **Bounded autonomy.** Each layer has its own limit: `max_steps` per agent turn, `max_attempts` per subtask
  and `integration_rounds` at the end, so a run always finishes with a definite status (`done`,
  `done_with_issues` or `failed`).
- **The reviewer cannot be fooled by "LGTM".** If the CI gate fails or no files were written, the verdict is
  forced to `REQUEST_CHANGES`, whatever the model said.
- **Auditability.** The run is fully reconstructable from `board.db`: who was asked what, what they replied,
  every tool observation, every test run and every review.

> ⚠️ `<run>` executes real code in the workspace directory. The command allowlist limits *which*
> programs start, not what Python code does, so run untrusted tasks in a container or VM.

## Project layout

```
agentforge/
  llm.py           OpenAI-compatible client (Ollama/9router/DeepSeek/Kimi) + scripted client
  store.py         SQLite board: tasks, subtasks, threads, messages, reviews, transcript export
  tools.py         sandboxed workspace, command allowlist, tag parser
  agents.py        role prompts, tool loop, plan/review parsers
  orchestrator.py  dispatcher, CI gate, cross-review matrix, fix loops, integration gate
  dashboard.py     zero-dependency live web UI
  cli.py           run / serve / transcript / ping
configs/           team.local.toml, team.hybrid.toml
examples/          offline demo, task specs, real run artifacts
tests/             unit + end-to-end tests with a deterministic fake LLM
```

## Tests

```bash
python -m pytest -q
```

The end-to-end tests drive the whole team with a deterministic fake LLM. They check that a
review rejection leads to a fix, that failing tests are routed back to the Coder, that the
cross-review matrix is respected, and that a malformed plan is retried. CI runs on Ubuntu and
Windows with Python 3.11 and 3.13.

## License

MIT
