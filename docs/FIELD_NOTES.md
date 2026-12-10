# Field notes: running a multi-agent team on small local models

AgentForge was developed against real local models on a laptop (RTX 2050, 4 GB VRAM, 12 GB RAM):
`qwen2.5-coder:3b` (fits entirely on the GPU) and `qwen2.5-coder:7b` (partly offloaded to the CPU).
Each failure below came from an actual run, `examples/tasks/textkit.md`. Each one was turned into
a framework mechanism and a regression test.

| # | Failure seen in a real run | Root cause | Mechanism added | Test |
|---|---|---|---|---|
| 1 | Coder wrote `relative/path.py`, then `mypkg/utils.py`: the example path from the tool guide | Small models copy examples literally | Placeholder paths are rejected with a list of the real workspace files. The guide uses an obvious `FILE_PATH` token. | `test_placeholder_path_rejected` |
| 2 | `ModuleNotFoundError: textkit` although `src/textkit.py` existed | The planner moved the file into `src/`, and tests import by module name | Workspace root and `src/` are on `PYTHONPATH` for every command | `test_src_layout_importable` |
| 3 | Coder answered with a Markdown block headed `# src/textkit.py`, and nothing was saved | Models default to Markdown | The parser accepts fenced blocks whose first line is a path comment, and nudges when no tags are found | `test_fenced_block_with_bare_path_comment` |
| 4 | The plan had 6 subtasks, one per function, all rewriting the same file | Over-eager decomposition | Adjacent subtasks with the same role and the same files are merged | `test_plan_merges_same_file_subtasks` |
| 5 | Tester output degenerated into `"AaAaAaAa…"` until `max_tokens`, so `</write_file>` was never emitted | Repetition loop | Truncated writes get a targeted "you were cut off, write less" retry. `frequency_penalty` passes through from `team.toml`. | `test_truncated_write_gets_specific_nudge` |
| 6 | The tester "fixed" failing tests by rewriting the **source** file, and peer review approved it | No separation of duties | Role-based write permissions: tester → `tests/` only, writer → docs only. Deliverable check: a tester must ship a test file. | `test_role_permissions` |
| 7 | Reviewer asked to *remove* the `ValueError` that the spec requires | The review prompt only had the task title | Reviewers and triage receive the full specification as "source of truth" | `test_reviewer_sees_full_specification` |
| 8 | Tests asserted `truncate("Hello, World!", 5) == "Hello..."`, which contradicts the spec, so the coder was blamed for a test bug | Nobody arbitrated between code and tests | **Triage agent**: compares each failing assertion with the spec, blames CODE, TESTS or BOTH, and routes the fix to the right owner | `test_triage_routes_wrong_tests_to_tester` |
| 9 | The coder rewrote byte-identical code over 3 fix rounds (temperature 0.1) | Deterministic decoding anchored on the current file | Identical rewrites are flagged to the agent, and temperature rises on each retry (0.4 → 0.7 → 0.9) | `test_identical_rewrite_is_flagged`, `test_retry_temperature_escalates` |
| 10 | Code was correct, but the 7B triage kept blaming CODE, and the coder kept re-submitting the same correct file | The triage judge was wrong, with no appeal path | **Dispute protocol**: a coder that leaves the implementation unchanged is "disputing" the report, so the next round goes to the tester | `test_coder_dispute_reroutes_to_tester` |

## Takeaways

- **Do not trust the model's own verdict.** The CI gate overrides "APPROVE" whenever checks fail
  or no files were written. Several 3B reviews approved code that failed the spec.
- **Separation of duties matters even for LLMs.** Without write permissions, the cheapest way
  for an agent to make tests pass is to edit whatever is in its way.
- **A spec is the only shared truth.** Every role that judges (reviewer, triage) gets the full
  specification. Testers must derive every expected value from it.
- **Bounded loops always end with an honest status.** When the models cannot converge, the run ends
  as `failed` with a full audit trail. It never claims success.
