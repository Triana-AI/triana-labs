# Triana Evals: build log

One entry per build step: what was built, what the verifier checked, how it stands against
`SPEC.md`, and anything redone. The verifier is separate from both the test author and the
implementation author.

## Step 1: formats, task store, set version, changelog (24 Dec 2026)

**Built.** `tasks add`, `tasks edit`, `tasks retire`, `tasks list`. Data models for every file
format in SPEC section 4. Set version and append-only changelog.

**Roles.** Tests: Sonnet. Implementation: Opus. Verifier: the orchestrating session.

**Verified.**

| Check | Result |
|---|---|
| Frozen acceptance tests | 68 of 68 pass on Python 3.14 and on Python 3.11 |
| Tests were RED before the implementation | 68 of 68 failed, all from the missing command line |
| Tests untouched by the implementation author | `git diff` on `tests/` and `SPEC.md` is empty |
| Lint, format, strict types | `ruff check`, `ruff format --check`, `mypy --strict` all clean |
| Verifier's own run of the command line | 17 extra cases, listed below |

Verifier's extra cases, none of them in the frozen tests: non-ASCII text is stored as real UTF-8; the
set version equals a value computed separately from the stored files; a path-traversal id, an
upper-case id, an unknown field, a judge check without a question, a number given where a boolean is
needed, and a scenario task carrying a conversation are each refused with exit code 2, one error
line and no traceback; retiring twice is refused; re-adding the id of a retired task is refused and
leaves the set directory byte-identical; a missing set directory lists as an empty set.

**Against the spec.**

| SPEC item | State |
|---|---|
| Section 4 formats: Message, Task, Check (9 kinds), Changelog line | Done and tested |
| Section 4 formats: Trace, Trial row, Error row, Run manifest, Label | Defined; not yet used or tested (steps 2 to 5) |
| Set version | Done and tested |
| `tasks add / edit / retire / list` | Done and tested |
| Exit codes and `--json` | Done and tested |

**Interpretations made, now part of the contract.** Unset optional arguments of a check (for example
`case_sensitive`) and a message's unset `time` are left out of the stored file; every top-level task
field is always written. The set version hashes ASCII-escaped JSON.

**Known gap.** If the changelog append fails after the task file is written, the two can disagree.
Not tested.

**Redone.** Nothing.

## Step 2: sockets, replay run, code checks, saved runs, resume (24 Dec 2026)

**Built.** `run` and `run --resume`. The socket caller (timeout, retries, four failure reasons, the
whole process group killed on timeout). All nine check kinds, including the judge socket call. Trial
rows, error rows, transcripts and the run manifest.

**Roles.** Tests: Sonnet. Implementation: Opus. Verifier: the orchestrating session.

**Verified.**

| Check | Result |
|---|---|
| Frozen acceptance tests | 135 of 135 pass (68 from step 1, 67 new) on Python 3.14 and 3.11 |
| Step 2 tests were RED before the implementation | 61 of 67 failed; the other 6 passed only because an unknown command also exits 2 |
| Tests and spec untouched by the implementation author | `git diff` on `tests/` and `SPEC.md` is empty |
| Lint, format, strict types | Clean |
| Exception handlers | Read one by one; none turns a failure into a default |
| Same agent, two runs | Identical grade for all 18 (task, trial) pairs |
| Run killed with SIGKILL part-way | 7 of 18 rows on disk, manifest `running`; resume gave 18 rows, 18 unique, same grades as an unbroken run, manifest `complete` |
| Resume after the task set changed | Refused, exit 2, names both set versions |
| Socket prints a log line before its JSON | Error row `socket_bad_json`; not graded |
| Cost given as an integer | Accepted |

**Defects the verifier found.** None was covered by a frozen test.

| # | Defect | Decision |
|---|---|---|
| 1 | `state` treated `1` as equal to `true` | Compare strictly by type |
| 2 | Default run id turned upper-case letters into dashes (`My Label` gave `--y--abel`) | Lower-case the label first |
| 3 | `--resume` with a different agent command ran, and the manifest kept the old command | Refuse when the agent or judge identity differs |
| 4 | An extra field in a socket response made every trial an error | Ignore unknown top-level response fields |

All four are written into SPEC "Corrections after step 2 verification" and are redone with step 3:
tests first, then the fix.

**Against the spec.**

| SPEC item | State |
|---|---|
| Section 5 sockets: envelope, failures, timeout, retries, identity | Done and tested |
| Section 4 checks, eight code kinds | Done and tested, with defect 1 open on `state` |
| `judge` check and judge socket | Implemented; smoke-checked by the implementation author only; frozen tests come in step 5 |
| Trial row, error row, manifest, transcript | Done and tested |
| `run`, `run --resume` | Done and tested, with defects 2 and 3 open |
| Scenario tasks | Recorded as `scenario_not_supported`, as the spec says |

**Known gaps.** A half-written last line in `trials.jsonl` after a hard crash makes resume stop with
a clear error instead of repairing the file. Process-group kill is POSIX only. Trials run one at a
time; there is no concurrency option.

## Step 3: metrics, diff, noise floor, and the four step 2 corrections (2026-12-24)

**Built.** `metrics.py` (pure arithmetic, no file reads): per-task tallies, mean pass rate, pass@k
and pass^k by the combinatorial formulas, Wilson interval, guardrails, paired difference with the
t table, flips, noise-floor verdict, triage counts. Commands `metrics RUN_ID` and
`diff A B [--save-noise-floor]`, and the `noise_floor.json` file. The four step 2 defects are fixed.

**Roles.** Tests by an independent test author (Sonnet) and frozen first: 37 of 51 failed for
missing behaviour. Code by an independent implementation author (Opus), who did not edit tests.
Verification by the orchestrator.

**Test defects found by the implementation author.** Both were checked against the SPEC by a test
author, who confirmed and fixed them; no assertion was weakened.

| Test | Defect | Fix |
|---|---|---|
| `test_k2_pass_at_and_hat` | Asserted pass^2 = 1/4 and also pass^2 != rate^2, but the fixture's rate was 0.5 | New fixture: rate 5/8, pass^2 1/2 |
| `test_resume_runs_only_missing_trials` (step 2) | Resumed with a different agent command, which the new correction refuses | Resumes with the same command |

**Verified.**

| Check | Result |
|---|---|
| ruff, ruff format, mypy strict | Clean |
| Tests for steps 1 to 3, Python 3.14 and 3.11 | 186 of 186 pass on both |
| Files changed by the implementation author | Only `src/triana_evals/` |
| Wilson interval by hand for 39 of 57 | 0.555 to 0.790, matches |
| Paired difference by hand, 100 of 102 against 59 of 102 over 34 tasks of 3 trials | -0.402, matches |
| pass@2 with one task excluded for having 1 graded trial | 13 of 23 tasks, matches; `tasks_excluded` 1 |
| Replay of an archived benchmark run through a no-model socket | 39 of 57, equal to the number the original run recorded |
| Same agent run twice, three different agents | Noise floors 0.000, 0.008, 0.021; saved per set version |
| Planted regressions against those noise floors | Verdict `outside` on three; `inside` on one whose pass count did not change |
| `--save-noise-floor` with two different agent labels | Refused, exit 2, file unchanged |
| `diff` with an unknown run id | Exit 2, no traceback |

**Against the spec.**

| SPEC item | State |
|---|---|
| Section 7 metrics and guardrails | Done and tested |
| `metrics`, `diff`, `--save-noise-floor`, warnings | Done and tested; `run_incomplete` and `judge_differs` warnings are implemented but have no frozen test |
| Corrections 1 to 4 from step 2 | Done and tested (19 cases) |
| Triage buckets in `diff` | Counted; every failure is `untriaged` until `triage` exists (step 5) |

**Known gaps.** The noise floor comes from one pair of runs. With a pair that happens to agree
exactly it is 0, and then any non-zero difference reads `outside`; the t interval printed beside it
is the safer guide. One real case showed this: a difference of -0.19 was `outside` while its
interval, -0.40 to 0.02, included zero. Text output of `metrics` lists every task and is long for
large sets.
