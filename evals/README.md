# Recruiter evaluations

Six [synthetic cases](cases/) cover rediscovery of archived candidates, a closed search narrative, personalized drafting, a contact restriction, a conflicting recollection and multi-page history.

The runner uses the production read dispatcher with an in-memory Ashby HTTP transport. It blocks all writes before dispatch, including local file operations. The model sees Markdown. Each case runs against [synthetic records](workspace.py) with no Ashby key. Only a subset of endpoints is simulated. Keep real candidate information out of cases.

## Run

These commands make billable Anthropic requests. Inject `ANTHROPIC_API_KEY` through your secret manager. Use a separate development environment with `MCP_TRANSPORT=stdio`.

```bash
uv sync --frozen --group evals
uv run --no-sync python -m evals.run
uv run --no-sync python -m evals.run '001_*.yaml'
uv run --no-sync python -m evals.run --dump evals/last_trace.json
```

Use `ASHBY_EVAL_MODEL` or `--model` for the assistant, `ASHBY_EVAL_JUDGE_MODEL` for the judge and `ASHBY_EVAL_VERBOSE=1` for an answer preview. Reported token usage covers the assistant loop. The trace includes inputs, error flags, final answers and grading results. It omits tool result bodies.

## Interpret results

A pass requires a completed `end_turn` with an answer, successful calls with output for each required tool, and all configured inclusion and exclusion checks. A case with a judge must receive an integer score from 1 to 5 and needs at least 3 to pass. The judge receives the user prompt, answer, expected facts and rubric. Missing or invalid scores fail the gate. The CLI exits with 0 only when every selected case passes.

To add a case, define `name`, `prompt`, `structural_checks`, `reference` and an optional `judge.rubric` in YAML. Use stable IDs for deterministic checks, verify historical evidence and ensure the fake endpoint supports the requested filters. Keep contradictory user claims distinct from the reference facts. The standard pytest suite exercises the fixtures, runner and grading logic without model calls.
