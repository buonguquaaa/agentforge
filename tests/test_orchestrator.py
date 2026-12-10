"""End-to-end tests of the team loop with a deterministic fake LLM."""
import json

from agentforge import Board, Orchestrator, ScriptedClient, Team, Workspace

PLAN = json.dumps([
    {"title": "Implement mathx", "role": "coder", "detail": "mathx.py with add(a, b) and div(a, b)", "files": ["mathx.py"]},
    {"title": "Test mathx", "role": "tester", "detail": "tests/test_mathx.py", "files": ["tests/test_mathx.py"]},
])

BUGGY = '<write_file path="mathx.py">\ndef add(a, b):\n    return a - b\n\ndef div(a, b):\n    return a / b\n</write_file>\n<done>implemented</done>'
FIXED = '<write_file path="mathx.py">\ndef add(a, b):\n    return a + b\n\ndef div(a, b):\n    if b == 0:\n        raise ZeroDivisionError("b is zero")\n    return a / b\n</write_file>\n<run>python -c "import mathx; print(mathx.add(2, 3))"</run>'
TESTS = ('<write_file path="tests/test_mathx.py">\nimport pytest\nfrom mathx import add, div\n\n'
         'def test_add():\n    assert add(2, 3) == 5\n\n'
         'def test_div_zero():\n    with pytest.raises(ZeroDivisionError):\n        div(1, 0)\n</write_file>\n'
         '<run>python -m pytest -q</run>')


def role_of(messages):
    sys = messages[0]["content"]
    for role in ("Planner", "Coder", "Tester", "Reviewer", "Writer", "Triage lead"):
        if f"You are the {role}" in sys:
            return role.split()[0].lower()
    raise AssertionError(sys[:80])


def make_brain(review_first_rejects: bool, coder_ships_bug_to_tester: bool):
    state = {"reviews": 0, "coder_calls": 0}

    def brain(messages):
        role = role_of(messages)
        last = messages[-1]["content"]
        if role == "planner":
            return PLAN
        if role == "triage":
            state["triage"] = state.get("triage", 0) + 1
            return "BLAME: CODE\nREASON:\n- add() must return a + b"
        if role == "reviewer":
            state["reviews"] += 1
            if review_first_rejects and state["reviews"] == 1:
                return "VERDICT: REQUEST_CHANGES\nCOMMENTS:\n- add() subtracts instead of adding\n- div must raise on zero"
            return "VERDICT: APPROVE\nCOMMENTS:\n- looks good"
        if role == "coder":
            if last.startswith("Observations"):
                return "<done>verified</done>"
            state["coder_calls"] += 1
            if state["coder_calls"] == 1:
                return BUGGY
            return FIXED
        if role == "tester":
            if last.startswith("Observations"):
                return "<done>tests written</done>"
            return TESTS
        raise AssertionError(role)

    return brain, state


def build(tmp_path, brain):
    llm = ScriptedClient(brain)
    team = Team.uniform(llm)
    ws = Workspace(tmp_path / "ws")
    board = Board(tmp_path / "board.db")
    return Orchestrator(team, ws, board, max_attempts=3, max_steps=4), board, llm


def test_review_rejection_then_fix(tmp_path):
    brain, state = make_brain(review_first_rejects=True, coder_ships_bug_to_tester=False)
    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "Build a tiny math library with tests")
    assert res.status == "done", res.test_output
    subs = board.subtasks(res.task_id)
    assert [s.status for s in subs] == ["done", "done"]
    assert subs[0].attempts == 2  # rejected once, fixed, approved
    verdicts = [r["verdict"] for r in board.reviews(res.task_id)]
    assert verdicts[0] == "REQUEST_CHANGES" and verdicts[-1] == "APPROVE"
    assert "a + b" in (orch.ws.root / "mathx.py").read_text()
    # audit trail exported
    md = (orch.ws.root / ".agentforge" / f"task-{res.task_id}.md").read_text(encoding="utf-8")
    assert "REQUEST_CHANGES" in md and "Thread" in md


def test_failing_tests_route_back_to_coder(tmp_path):
    brain, state = make_brain(review_first_rejects=False, coder_ships_bug_to_tester=True)
    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "Build a tiny math library with tests")
    # buggy code was approved by the (lenient) reviewer, but the tester's tests
    # caught it and the fix loop sent it back to the coder.
    assert res.status == "done", res.test_output
    assert state["coder_calls"] >= 2
    assert state["triage"] >= 1  # the failure was triaged before routing
    msgs = [m for t in board.threads(res.task_id) for m in board.messages(t["id"]) if m["kind"] == "test"]
    assert any(m["content"].startswith("FAIL") for m in msgs)
    assert msgs[-1]["content"].startswith("PASS")


def test_cross_review_matrix(tmp_path):
    brain, _ = make_brain(False, False)
    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "x")
    pairs = {(r["author"], r["reviewer"]) for r in board.reviews(res.task_id)}
    assert ("coder", "reviewer") in pairs
    assert ("tester", "coder") in pairs  # tests are peer-reviewed by the coder


def test_planner_garbage_is_retried(tmp_path):
    replies = iter(["sure! here is my plan: step one...", PLAN])

    def brain(messages):
        if role_of(messages) == "planner":
            return next(replies)
        return make_brain(False, False)[0](messages)

    orch, board, _ = build(tmp_path, brain)
    task = board.create_task("t", "d")
    subs = orch.plan(task)
    assert [s.role for s in subs] == ["coder", "tester"]


def test_stats_summary(tmp_path):
    brain, _ = make_brain(review_first_rejects=True, coder_ships_bug_to_tester=False)
    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "x")
    st = board.stats(res.task_id)
    assert st["status"] == "done" and st["subtasks_done"] == 2
    assert st["changes_requested"] == 1 and st["reviews"] == 3
    assert st["ci_runs"] >= 3 and st["tool_calls"] >= 3


def test_reviewer_sees_full_specification(tmp_path):
    brain, _ = make_brain(False, False)
    orch, board, llm = build(tmp_path, brain)
    orch.run("mathx", "SPEC-MARKER: div must raise ZeroDivisionError")
    review_prompts = [c[-1]["content"] for c in llm.calls if "You are the Reviewer" in c[0]["content"]]
    assert review_prompts and all("SPEC-MARKER" in p for p in review_prompts)


def test_triage_routes_wrong_tests_to_tester(tmp_path):
    """Correct code + a test that contradicts the spec -> triage blames TESTS -> tester fixes it."""
    good = FIXED.replace('<run>python -c "import mathx; print(mathx.add(2, 3))"</run>', "<done>ok</done>")
    bad_tests = TESTS.replace("add(2, 3) == 5", "add(2, 3) == 6")
    state = {"tester": 0, "triage": 0}

    def brain(messages):
        role, last = role_of(messages), messages[-1]["content"]
        if role == "planner":
            return PLAN
        if role == "triage":
            state["triage"] += 1
            return "BLAME: TESTS\nREASON:\n- test_add expects 6 but 2 + 3 is 5"
        if role == "reviewer":
            return "VERDICT: APPROVE\nCOMMENTS:\n- ok"
        if last.startswith("Observations"):
            return "<done>done</done>"
        if role == "coder":
            return good
        state["tester"] += 1
        return bad_tests if state["tester"] == 1 else TESTS

    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "add(a, b) returns the sum")
    assert res.status == "done", res.test_output
    assert state["triage"] == 1 and state["tester"] == 2
    assert "a + b" in (orch.ws.root / "mathx.py").read_text()


def test_coder_dispute_reroutes_to_tester(tmp_path):
    """Triage wrongly blames CODE; the coder re-submits unchanged code -> next round goes to the tester."""
    good = FIXED.replace('<run>python -c "import mathx; print(mathx.add(2, 3))"</run>', "<done>ok</done>")
    bad_tests = TESTS.replace("add(2, 3) == 5", "add(2, 3) == 6")
    state = {"tester": 0, "triage": 0}

    def brain(messages):
        role, last = role_of(messages), messages[-1]["content"]
        if role == "planner":
            return PLAN
        if role == "triage":
            state["triage"] += 1
            return "BLAME: CODE\nREASON:\n- (wrong) add is broken"
        if role == "reviewer":
            return "VERDICT: APPROVE\nCOMMENTS:\n- ok"
        if last.startswith("Observations"):
            return "<done>done</done>"
        if role == "coder":
            return good
        state["tester"] += 1
        return bad_tests if state["tester"] == 1 else TESTS

    orch, board, _ = build(tmp_path, brain)
    res = orch.run("mathx", "add(a, b) returns the sum")
    assert res.status == "done", res.test_output
    disputes = [m for t in board.threads(res.task_id) for m in board.messages(t["id"]) if m["kind"] == "dispute"]
    assert disputes and state["tester"] == 2
