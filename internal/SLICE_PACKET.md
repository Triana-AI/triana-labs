# Active implementation slice

## TRIANA-EVALS-V1 — 2026-12-24

Status: **ENTRY GATE FROZEN**

Slice ID: `TRIANA-EVALS-V1`, executed as five serial sub-slices (steps 1 to 5 of
`triana-evals/SPEC.md` section 9).

Canonical base: `ba44e8e` on `main`. Branch: `codex/triana-evals`.

Owner outcome: a small command-line eval harness and task-set maintainer for conversational agents,
per the 2026-12-24 decision-log entry. This is a new package beside Triana Labs Preview. It does not
change the Labs charter, the frozen Release Review V1, or any contract in `triana-core/`.

Contract: `triana-evals/SPEC.md` is the input/output contract and public behaviour table for every
sub-slice. Tests are black-box against the `triana-evals` command line and the files it writes.

Authority:

- Deterministic code owns task identity, set version, trial pairing, denominators, metrics and
  comparability.
- An LLM is only ever behind a user-supplied socket (agent or judge). Its identity is recorded in the
  run manifest. Triana Evals makes no model call itself.
- A human owns labels and triage buckets.

Privacy and execution location: everything runs locally. Tests use made-up fixtures only. Real
traces, real runs and provider outputs never enter Git.

Abort versus typed gap: malformed input, an unknown schema version or an invalid task aborts with
exit code 2. A socket failure, a missing end state or a judge failure is a typed error row; it is
never a pass or a fail and never enters a pass-rate denominator.

Provenance: no code is copied. Adapters are written from observed file shapes. Ideas only from the
τ-bench pass^k definition.

Seed policy: `tasks split` takes an explicit `--seed`. Tests that use random stub agents derive
their outcomes from a hash of the trial id, never from ambient entropy.

Change budget:

- Production paths: `triana-evals/src/**`, `triana-evals/pyproject.toml`, `triana-evals/uv.lock`,
  `triana-evals/README.md`.
- Test paths: `triana-evals/tests/**`.
- Orchestrator paths: `triana-evals/SPEC.md`, `internal/SLICE_PACKET.md`,
  `internal/DECISION_LOG.md`, `.gitignore`.
- Untouched: everything else in the repository.
- Dependencies: `pydantic` at runtime; `pytest`, `ruff`, `mypy` for development. Nothing else.

Roles: an independent test author writes the tests for each sub-slice and shows a valid RED; a
separate implementation author makes them pass without editing tests; the orchestrator verifies and
commits.

Verification, from `triana-evals/`:

```text
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q
```

Non-goals: scenario runs and the user socket, a demo command, Langfuse and LangSmith adapters,
dashboards, hosted service, any change outside the change budget.
