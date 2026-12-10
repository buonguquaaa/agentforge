import pytest

from agentforge.agents import parse_plan, parse_review
from agentforge.llm import strip_reasoning
from agentforge.store import Board
from agentforge.tools import Workspace, WorkspaceError, parse_actions


def test_parse_actions_in_order():
    text = """I'll write it.
<write_file path="a.py">
x = 1
</write_file>
<run>python -m pytest -q</run>
<read_file path="a.py"/>
<list_files/>
<done>all good</done>"""
    acts = parse_actions(text)
    assert [a.tool for a in acts] == ["write_file", "run", "read_file", "list_files", "done"]
    assert acts[0].args == {"path": "a.py", "content": "x = 1\n"}


def test_parse_markdown_fence_inside_write_is_stripped():
    acts = parse_actions('<write_file path="b.py">\n```python\nprint(1)\n```\n</write_file>')
    assert acts[0].args["content"] == "print(1)"


def test_parse_fenced_file_fallback():
    acts = parse_actions("```python\n# file: pkg/m.py\ndef f():\n    return 1\n```")
    assert acts[0].tool == "write_file" and acts[0].args["path"] == "pkg/m.py"


def test_tags_inside_file_body_are_not_executed():
    acts = parse_actions('<write_file path="doc.md">\nuse <run>rm -rf /</run> carefully\n</write_file>')
    assert [a.tool for a in acts] == ["write_file"]


def test_workspace_blocks_escape(tmp_path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.write("../evil.txt", "x")
    with pytest.raises(WorkspaceError):
        ws.resolve("a/../../evil")
    ws.write("/abs/ok.txt", "fine")  # leading slash is treated as relative
    assert (tmp_path / "abs" / "ok.txt").exists()


def test_workspace_command_allowlist(tmp_path):
    ws = Workspace(tmp_path)
    code, out = ws.run("cmd /c dir")
    assert code == 126 and "not allowed" in out
    code, out = ws.run('python -c "print(6*7)"')
    assert code == 0 and "42" in out


def test_parse_plan_normalises_roles_and_trailing_commas():
    plan = parse_plan('Plan:\n[{"title": "a", "role": "Developer"}, {"title": "b", "role": "QA", "files": ["t.py"]},]')
    assert [p["role"] for p in plan] == ["coder", "tester"]
    assert plan[1]["files"] == ["t.py"]


def test_parse_review_variants():
    assert parse_review("VERDICT: APPROVE\nCOMMENTS:\n- ok")[0] == "APPROVE"
    assert parse_review("**VERDICT:** REQUEST CHANGES\nCOMMENTS:\n- bug")[0] == "REQUEST_CHANGES"
    assert parse_review("I would reject this")[0] == "REQUEST_CHANGES"


def test_strip_reasoning():
    assert strip_reasoning("<think>hmm</think>\nanswer") == "answer"
    assert strip_reasoning("half thought</think> final") == "final"


def test_board_threads_and_transcript():
    b = Board()
    t = b.create_task("T", "desc")
    s = b.add_subtask(t, "do", "detail", "coder")
    th = b.open_thread(t, "topic", s)
    b.post(th, "coder", "hello", recipient="reviewer")
    b.add_review(s, "reviewer", "coder", "APPROVE", "nice")
    md = b.transcript_markdown(t)
    assert "hello" in md and "APPROVE" in md and "| 1 | do | coder | todo | 0 |" in md


def test_placeholder_path_rejected(tmp_path):
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.write("mypkg/utils.py", "x = 1")


def test_src_layout_importable(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("src/kit.py", "VALUE = 7")
    code, out = ws.run('python -c "import kit; print(kit.VALUE)"')
    assert code == 0 and "7" in out


def test_fenced_block_with_bare_path_comment():
    acts = parse_actions("```python\n# src/textkit.py\n\nimport os\n```")
    assert acts[0].tool == "write_file" and acts[0].args["path"] == "src/textkit.py"
    assert parse_actions("```python\n# just a comment\nx = 1\n```") == []


def test_plan_merges_same_file_subtasks():
    plan = parse_plan('[{"title":"slugify","role":"coder","files":["t.py"]},'
                      '{"title":"count","role":"coder","files":["t.py"]},'
                      '{"title":"tests","role":"tester","files":["tests/test_t.py"]}]')
    assert [p["title"] for p in plan] == ["slugify + count", "tests"]


def test_role_permissions(tmp_path):
    from agentforge.agents import Agent
    from agentforge.llm import ScriptedClient
    from agentforge.tools import Action

    ws, board = Workspace(tmp_path), Board()
    tester = Agent("tester", "tester", ScriptedClient([]), board, ws)
    writer = Agent("writer", "writer", ScriptedClient([]), board, ws)
    assert tester._permission_error(Action("write_file", {"path": "src/app.py", "content": ""}))
    assert tester._permission_error(Action("write_file", {"path": "tests/test_app.py", "content": ""})) is None
    assert writer._permission_error(Action("write_file", {"path": "app.py", "content": ""}))
    assert writer._permission_error(Action("write_file", {"path": "README.md", "content": ""})) is None


def test_truncated_write_gets_specific_nudge(tmp_path):
    from agentforge.agents import Agent
    from agentforge.llm import ScriptedClient

    board = Board()
    t = board.create_task("t", "d")
    th = board.open_thread(t, "x")
    llm = ScriptedClient(['<write_file path="tests/test_a.py">\nassert 1\nassert 1\nassert 1',
                          '<write_file path="tests/test_a.py">\ndef test_a():\n    assert 1\n</write_file><done>ok</done>'])
    res = Agent("tester", "tester", llm, board, Workspace(tmp_path)).work("go", th)
    assert res.finished and (tmp_path / "tests" / "test_a.py").exists()
    assert "cut off" in llm.calls[1][-1]["content"]


def test_identical_rewrite_is_flagged(tmp_path):
    ws = Workspace(tmp_path)
    ws.write("a.py", "x = 1")
    ws.changed.clear()
    msg = ws.write("a.py", "x = 1\n")
    assert "IDENTICAL" in msg and not ws.changed


def test_retry_temperature_escalates():
    from agentforge.orchestrator import Orchestrator
    temps = [Orchestrator._retry_temperature(i) for i in (1, 2, 3, 4)]
    assert temps[0] is None and temps[1] < temps[2] <= temps[3] <= 0.9
