"""Load a team from ``team.toml``.

Example::

    [models.coder-local]
    base_url = "http://localhost:11434/v1"
    model = "qwen2.5-coder:3b"

    [models.deepseek]
    base_url = "https://api.deepseek.com/v1"
    model = "deepseek-chat"
    api_key_env = "DEEPSEEK_API_KEY"

    [roles]
    planner = "deepseek"
    coder = "coder-local"
    tester = "coder-local"
    writer = "coder-local"
    reviewer = "deepseek"
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from .llm import client_from_spec
from .orchestrator import ROLES, Team


def load_team(path: str | Path) -> tuple[Team, dict]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    models = data.get("models", {})
    roles = data.get("roles", {})
    default = roles.get("default")
    clients = {}
    mapping = {}
    for role in ROLES:
        key = roles.get(role, default)
        if key not in models:
            raise ValueError(f"role {role!r} uses unknown model {key!r}")
        if key not in clients:
            clients[key] = client_from_spec({"name": key, **models[key]})
        mapping[role] = clients[key]
    return Team(mapping), data.get("orchestrator", {})
