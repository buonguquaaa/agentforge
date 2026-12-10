"""AgentForge: an autonomous, role-specialised multi-agent software team."""
from .agents import Agent
from .llm import OpenAICompatClient, ScriptedClient
from .orchestrator import Orchestrator, RunResult, Team
from .store import Board
from .tools import Workspace

__all__ = ["Agent", "Board", "OpenAICompatClient", "Orchestrator", "RunResult", "ScriptedClient", "Team", "Workspace"]
__version__ = "0.1.0"
