"""Run the full team loop with a scripted fake LLM: no GPU, no API key.

    python examples/offline_demo.py && agentforge serve --db runs/offline/.agentforge/board.db
"""
import json
import shutil
from pathlib import Path

from agentforge import Board, Orchestrator, ScriptedClient, Team, Workspace

PLAN = json.dumps([
    {"title": "Implement stack", "role": "coder", "detail": "stack.py: class Stack with push, pop, peek, __len__; pop/peek on empty raise IndexError", "files": ["stack.py"]},
    {"title": "Test stack", "role": "tester", "detail": "tests/test_stack.py", "files": ["tests/test_stack.py"]},
])
V1 = '<write_file path="stack.py">\nclass Stack:\n    def __init__(self):\n        self._items = []\n\n    def push(self, x):\n        self._items.append(x)\n\n    def pop(self):\n        return self._items.pop()\n\n    def peek(self):\n        return self._items[0]\n\n    def __len__(self):\n        return len(self._items)\n</write_file>\n<done>Stack implemented</done>'
V2 = '<write_file path="stack.py">\nclass Stack:\n    """LIFO stack."""\n\n    def __init__(self):\n        self._items = []\n\n    def push(self, x):\n        self._items.append(x)\n\n    def pop(self):\n        if not self._items:\n            raise IndexError("pop from empty stack")\n        return self._items.pop()\n\n    def peek(self):\n        if not self._items:\n            raise IndexError("peek at empty stack")\n        return self._items[-1]\n\n    def __len__(self):\n        return len(self._items)\n</write_file>\n<run>python -c "from stack import Stack; s=Stack(); s.push(1); s.push(2); print(s.peek())"</run>'
TESTS = '<write_file path="tests/test_stack.py">\nimport pytest\nfrom stack import Stack\n\n\ndef test_lifo():\n    s = Stack()\n    s.push(1)\n    s.push(2)\n    assert s.peek() == 2\n    assert s.pop() == 2\n    assert len(s) == 1\n\n\ndef test_empty_raises():\n    with pytest.raises(IndexError):\n        Stack().pop()\n    with pytest.raises(IndexError):\n        Stack().peek()\n</write_file>\n<run>python -m pytest -q</run>'

state = {"reviews": 0, "coder": 0}


def brain(messages):
    system, last = messages[0]["content"], messages[-1]["content"]
    if "You are the Planner" in system:
        return PLAN
    if "You are the Reviewer" in system:
        state["reviews"] += 1
        if state["reviews"] == 1:
            return ("VERDICT: REQUEST_CHANGES\nCOMMENTS:\n- peek() returns the bottom item (index 0), must be the top (-1)\n"
                    "- pop()/peek() on an empty stack must raise IndexError with a clear message")
        return "VERDICT: APPROVE\nCOMMENTS:\n- correct LIFO semantics and error handling"
    if last.startswith("Observations"):
        return "<done>verified by running it</done>"
    if "You are the Coder" in system:
        state["coder"] += 1
        return V1 if state["coder"] == 1 else V2
    return TESTS


if __name__ == "__main__":
    root = Path("runs/offline")
    shutil.rmtree(root, ignore_errors=True)
    ws = Workspace(root)
    board = Board(root / ".agentforge" / "board.db")
    orch = Orchestrator(Team.uniform(ScriptedClient(brain)), ws, board, log=print)
    res = orch.run("Stack data structure", "Implement a Stack class with tests.")
    print(f"\nstatus: {res.status} | files: {res.files}")
    print(f"transcript: {root / '.agentforge' / f'task-{res.task_id}.md'}")
