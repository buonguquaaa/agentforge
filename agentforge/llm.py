"""LLM backends.

Every backend speaks the same tiny interface: ``complete(messages) -> str``.
The OpenAI-compatible client covers almost every provider you would want:

* Ollama (local)          http://localhost:11434/v1
* 9router (local gateway) http://localhost:20128/v1
* DeepSeek                https://api.deepseek.com/v1
* Moonshot / Kimi         https://api.moonshot.ai/v1
* OpenRouter, vLLM, LM Studio, llama.cpp server, ...

No third-party dependency is needed: requests go through ``urllib``.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Protocol, Sequence

Message = dict  # {"role": "system"|"user"|"assistant", "content": str}


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    name: str

    def complete(self, messages: Sequence[Message], temperature: float | None = None) -> str: ...


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def strip_reasoning(text: str) -> str:
    """Remove ``<think>`` blocks emitted by reasoning models (DeepSeek-R1, QwQ...)."""
    text = _THINK_RE.sub("", text)
    if "</think>" in text:  # unterminated opening tag was trimmed by the server
        text = text.split("</think>", 1)[1]
    return text.strip()


@dataclass
class OpenAICompatClient:
    base_url: str
    model: str
    api_key: str | None = None
    temperature: float = 0.2
    max_tokens: int = 2048
    timeout: float = 600.0
    retries: int = 2
    name: str = ""
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        if not self.name:
            self.name = self.model

    def complete(self, messages: Sequence[Message], temperature: float | None = None) -> str:
        body = {
            "model": self.model,
            "messages": list(messages),
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens,
            "stream": False,
            **self.extra,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers=headers,
            method="POST",
        )
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                content = payload["choices"][0]["message"].get("content") or ""
                return strip_reasoning(content)
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                last = exc
                time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"{self.name}: request to {self.base_url} failed: {last}")


@dataclass
class ScriptedClient:
    """Deterministic backend for tests and offline demos.

    ``script`` is either a list of canned replies (consumed in order) or a
    callable ``(messages) -> str``.
    """

    script: list[str] | Callable[[Sequence[Message]], str]
    name: str = "scripted"
    calls: list[list[Message]] = field(default_factory=list)

    def complete(self, messages: Sequence[Message], temperature: float | None = None) -> str:
        self.calls.append(list(messages))
        if callable(self.script):
            return self.script(messages)
        if not self.script:
            raise LLMError("ScriptedClient ran out of replies")
        return self.script.pop(0)


PASSTHROUGH = ("top_p", "frequency_penalty", "presence_penalty", "seed", "stop")


def client_from_spec(spec: dict) -> LLMClient:
    """Build a client from a ``[models.<name>]`` table of ``team.toml``."""
    kind = spec.get("kind", "openai")
    if kind != "openai":
        raise LLMError(f"unknown model kind: {kind}")
    key = spec.get("api_key")
    if not key and spec.get("api_key_env"):
        key = os.environ.get(spec["api_key_env"])
    return OpenAICompatClient(
        base_url=spec["base_url"],
        model=spec["model"],
        api_key=key,
        temperature=float(spec.get("temperature", 0.2)),
        max_tokens=int(spec.get("max_tokens", 2048)),
        timeout=float(spec.get("timeout", 600)),
        name=spec.get("name", spec["model"]),
        extra={k: spec[k] for k in PASSTHROUGH if k in spec},
    )
