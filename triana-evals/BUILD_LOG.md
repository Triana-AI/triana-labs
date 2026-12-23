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
