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

## Correction to steps 1 to 3 (2026-12-24)

The entries above say the tests ran on Python 3.14 and 3.11. That was wrong: the project's default
interpreter is 3.11.7, so both runs were on 3.11. From step 5 on, the second run is on Python
3.13.14, and the interpreter version is printed as part of the gate.

## Step 4: import with personal-data scrub, grade-traces (2026-12-24)

**Built.** `scrub.py`, adapters `chat-jsonl` and `tau2`, commands `import` and `grade-traces`.

**Roles.** Tests by an independent test author (Sonnet), frozen first: 59 of 81 failed for missing
commands. Code by an independent implementation author (Opus). Verification by the orchestrator.

**Verified.**

| Check | Result |
|---|---|
| Step 4 tests | 81 of 81 pass before the phone redo; no test defect reported |
| Import of an archived benchmark run (57 simulations) | 57 traces; 39 with reward 1.0, equal to a direct count |
| Email addresses left after import, two real sources | 0 and 0 |
| Import of 34 private conversations | 32 traces; the other 2 had no completed turn |
| `grade-traces` with code checks on those 32 traces, no model call | 3 of 32 fail one check; a separate direct count gives the same 3 |

**Defect the verifier found: the phone rule in the SPEC, not the code.** "7 or more digits" turned
about 3,700 ten-digit product ids, about 1,400 order numbers and 23 dates into `[phone]`. That
destroys the tool-call arguments checks read. Decision: a narrower rule (a leading `+`, or three or
more digit groups of 10 to 15 digits in total). Redone test-first: a test author changed the scrub
tests (14 failed against the old rule), then the implementation author fixed `scrub.py`.
After the redo the same archive import has 0 `[phone]` marks and the private import has 0.

**Against the spec.**

| SPEC item | State |
|---|---|
| Section 8 scrub: email, phone (corrected rule), `--scrub-field` | Done and tested |
| Adapters `chat-jsonl`, `tau2` | Done and tested |
| `import`, `grade-traces` | Done and tested |

**Known gaps.** An unformatted phone number without `+` is not scrubbed. Names and street addresses
are not scrubbed at all; the scrub is a pattern filter, not a guarantee. A disk error half-way
through an import leaves the files already written.

## Step 5: judge, label, agree, show, triage, split, health, graduate (2026-12-24)

**Built.** Commands `label`, `agree`, `show` (held-out failures withheld unless asked), `triage`,
`tasks split`, `tasks health`, `tasks graduate`. The judge check from step 2 now has frozen tests.

**Roles.** Tests by an independent test author (Sonnet), frozen first: 67 of 83 failed for missing
commands; 16 judge tests already passed. Code by an independent implementation author (Opus), who
reported no test defect. Verification by the orchestrator.

**Verified.**

| Check | Result |
|---|---|
| ruff, ruff format, mypy strict over the whole package | Clean |
| Full suite on Python 3.11.7 and 3.13.14 | 367 of 367 pass on both |
| Files changed by the implementation author | Only `src/triana_evals/` |
| `triage` on two real failed trials, then `diff` | Bucket counts move from `untriaged 12` to `agent_gap 2, untriaged 10` |
| `triage` with an unknown bucket | Refused, exit 2 |
| `tasks split --held-out 0.3` on a 65-task set | 22 held out, 43 tune, 22 changelog lines; a second run with the same seed changes nothing |
| `show` after the split | 4 failed trials withheld, with the flag to show them named |
| `tasks health` on three real sets | Flags `always_pass`, `always_fail`, `half_pass` as expected (see step 6) |
| `tasks graduate` on a copy of a set | 57 always-pass tasks moved to `regression`, one changelog line each |
| `label` 12 judge verdicts by hand, then `agree` | 12 of 12 agree; 0 of either error kind |
| `label` with grade `maybe` | Refused, exit 2 |

**Against the spec.** Every row of the section 6 command table now exists and has frozen tests.
Deferred, as decided before the build: the `user` socket and scenario tasks, a demo set, and
adapters for hosted trace stores.

**Known gaps.** A split or graduate changes the set version, so earlier runs stop counting for
`health` and the noise floor (seen: 65 of 65 tasks read `never_run` right after a split). Split
before the first runs. `agree` and `health` JSON shapes were fixed in the SPEC only after the tests
were written, so their tests search the output more loosely than the others.

## Step 6: three agents, free tests then paid tests (2026-12-24)

Three different conversational agents were run through the same tool with no change to the tool's
code between them (0 lines). Each agent needed only a wrapper command outside this repository.
Wrapper and task-building code, all agents together: 808 lines. Tool: 2,899 lines.

| Agent | Tasks x trials | Baseline 1 | Baseline 2 | Noise floor | Planted fault | Paired difference (95% interval) | Verdict |
|---|---|---|---|---|---|---|---|
| A: retail benchmark agent, live | 34 x 3 | 100 of 102 | 100 of 102 | 0.000 | policy text removed: 100 of 102 | 0.000 (-0.055 to 0.055) | inside |
| A, second fault | 34 x 3 | same | same | 0.000 | forced second confirmation: 59 of 102 | -0.402 (-0.545 to -0.259) | outside |
| B: tool-planning chat agent | 65 x 2 | 126 of 128 | 124 of 125 | 0.008 | sees first six words only: 112 of 124 | -0.078 (-0.144 to -0.012) | outside |
| C: guarded help agent, model judge | 24 x 2 | 21 of 47 | 20 of 48 | 0.021 | evidence withheld: 10 of 37 | -0.190 (-0.400 to 0.019) | outside, but the interval includes zero |

Free tests (no model call):

| Test | Result |
|---|---|
| Replay of agent A's archived run through a no-model socket | 39 of 57, equal to the recorded number |
| Action checks against the benchmark's own reward, 56 archived tasks | Agree on 44 of 56; 11 pass the reward but fail an action check; 1 the reverse |
| `grade-traces` on 32 private agent C conversations, code checks only | 3 of 32 fail; confirmed by a separate count |

What the tests showed about the tool:

1. A task set can be blind to a change. Removing the policy changed nothing in 102 trials because
   each task was cut after the customer had confirmed. `tasks health` flags it: 15 of 34 tasks are
   `always_pass`. Passing scores on such a set say little.
2. Errors stayed out of the pass rate on real failures: 11 output-limit failures in the agent C
   fault run and 2 to 6 invalid-model-response failures per agent B run were error rows, not fails.
3. Exact-argument action checks are stricter than the benchmark's end-state reward (11 of 56 tasks
   reach the right end state by other calls). `agree` exists to measure that gap before trusting a check.
4. The single-pair noise floor is weak evidence (see step 3 gaps). The interval is the safer guide.
5. The low agent C baseline is the agent not stating the expected facts, not judge error, on the
   12 verdicts checked (12 of 12 agree). Twelve is a small sample, labelled by a model, not a person.

Model spend for all of step 6: 0.90 USD of a 2 USD limit. Raw runs, wrappers and private traces
stay outside this repository.

## Step 7: judge lock, refusal across judges, rejudge (24 Dec 2026)

Why: the owner asked what happens to old comparisons when the judge model changes, and decided the
judge must be a pinned API model, never the coding agent.

Built (SPEC section 11):

- `--judge-lock FILE` on `run`, `run --resume`, `grade-traces`, `rejudge`. The lock names provider,
  model, model version, prompt file, settings and upgrade policy. The tool hashes the prompt file and
  folds the lock into the judge identity.
- `diff` exits 2 when two runs were graded by different judges; `--allow-judge-mismatch` overrides;
  `--save-noise-floor` never saves across judges. New warning `judge_unpinned`.
- `rejudge RUN --run-id NEW --judge CMD`: grades a finished run's saved transcripts again and writes
  a new run. No agent call.
- `AGENT.md`: the working guide for a coding agent.

Roles: Sonnet wrote the tests (116 new), Opus wrote the code (`src/` only), the verifier ran the gate
and the real-data checks and changed neither.

Verified by the verifier:

- Gate: ruff, format and mypy clean; 483 of 483 tests pass on Python 3.11.7 and on Python 3.13.14.
- Real data, saved runs of the guarded help agent (agent C), no agent calls, 7 rejudge passes:

| Comparison on the same saved replies | Judge verdicts that differ |
|---|---|
| Pinned small model, two passes | 1 of 72 |
| Old unpinned judge wrapper vs pinned small model (same model, same prompt text) | 3 of 72 |
| Pinned small model vs pinned mid-size model, three runs | 6 of 200 |

- `diff` between an original run and its re-judged copy: exit 2, both judge identities named.
- `--save-noise-floor` across two judges: exit 2, also with the override flag.
- The source run directory is byte-identical before and after `rejudge`.
- The planted fault reads alike under both judges: -0.190 (-0.400 to 0.019) and -0.167 (-0.374 to
  0.041). Both intervals include zero.

What this showed about evals: on this sample a change of judge model moved about as many verdicts
as running the same pinned judge twice. Pinning removes silent change; it does not remove judge
noise. The samples are small, so this is a direction, not a size.

Found and redone: the noise floor was stored per set version only, so saving the floor for one judge
replaced the other judge's floor. Corrected test-first (SPEC, last subsection): the floor is keyed
by set version and judge identity. After the fix: 499 of 499 tests pass on Python 3.11.7 and on
Python 3.13.14; on the real runs each judge kept its own floor (0.021 and 0.000), and runs graded
by the old unpinned judge read `unknown`.

Known gaps:

- The tool trusts the lock file. Only the wrapper can check that the provider really answered with
  the locked model version (the verifier's wrapper does; it exits non-zero on a mismatch).
- The upgrade policy of the two judge deployments was not checked.
- No command repeats judge calls or reports judge noise; it was measured here by re-judging twice.
- A re-judged run counts as one more run in `tasks health`.
- The judge is still not measured against human labels.

Model spend for step 7: 0.14 USD (total 1.04 of a 2 USD limit; the mid-size model's price was not
known and was counted at a deliberately high guess).

## Step 8: trace to task, blind labelling, stale labels, cold-trial corrections (24 Dec 2026)

Why: the first cold trial (a fresh coding agent with only `AGENT.md`) finished the loop but showed
that the noise floor read 0.000 while 4 of 12 tasks flipped, that there was no recipe for turning a
trace into a task, and that `run` printed nothing while working. The owner also asked for the missing
data-maintenance pieces.

Built (SPEC section 12 and the two sections after it):

- `tasks from-trace TRACE --list` and `--cut N --id ID --checks FILE --reason TEXT`: builds a task
  from an imported trace, cut at a user message. Refuses a cut on an assistant message.
- `label-queue RUN --out FILE [--n N] [--seed S]`: a blind sheet of judge decisions, half failed and
  half passed, in mixed order, with no verdict and no reason in the file. `label --from FILE --who NAME`
  records the filled sheet.
- Stale labels: each label stores a short hash of the check it graded. `agree` drops labels whose
  check has since been reworded and reports them as `stale`.
- Noise floor is now the 95% half-width of the paired difference between two baseline runs. Old
  entries without `method` are ignored. Saving needs at least 2 shared tasks.
- A `warning:` line when a task conversation holds scrub placeholders.
- One progress line per finished trial on stderr for `run`, `run --resume` and `rejudge`.
- MIT licence for this package.

Roles: Sonnet wrote the tests (179 new, plus updates to five older files), Opus wrote the code
(`src/` only), the verifier ran the gate and the real-data checks and changed neither.

Verified by the verifier:

- Gate: ruff, format and mypy clean; 679 of 679 tests pass on Python 3.11.7 and on Python 3.13.
- Noise floor, old method against new, on saved runs:

| Set | Old floor | New floor | Planted change | Verdict now |
|---|---|---|---|---|
| Cold trial, 12 tasks | 0.000 | 0.303 | -0.292 | inside (was outside) |
| Recruiter chat agent | 0.008 | 0.015 | -0.078 | outside |
| Guarded help agent, pinned small judge | 0.021 | 0.116 | -0.190 | outside |
| Public benchmark, live | 0.000 | 0.000 | -0.402 | outside |

- Blind sheet from a real run: 20 items, 10 passed and 10 failed behind it, 0 judge reasons in the
  file; 10 filled grades recorded; after one check was reworded, `agree` showed `stale 2`.
- Trace to task on real conversations (kept outside this repository): 15 tasks built with no model
  call, each cut just before a reply that showed a known failure. Replayed twice at 2 trials per task:
  9 of 23 graded trials passed with 7 errors, then 14 of 26 with 4 errors. Noise floor 0.228.

Known gaps:

- A check has no time limit. A slow regular expression hung `grade-traces` for over two minutes.
- The public-benchmark floor is 0.000 because its two baselines agreed on every task; that is weak
  evidence of a small floor.
- Replayed real turns do not carry the command outputs the original agent had.
- The 50 human labels are not collected yet, so the judge is still unmeasured against a person.

## Step 9: dashboard, time split, check time limit, install script (24 Dec 2026)

Why: the owner asked for a tool that is reasonably usable by any coding agent, one page to see the
results, a view of what takes the time, and a proper fix for the check that hung.

Built (SPEC section 13):

- `dashboard --set [NAME=]DIR ... --out FILE`: one HTML file, no network, data embedded once as JSON.
  Sections: summary, runs (pass rate, interval, noise floor), time, task-by-run grid. Never holds
  conversation text; never names a held-out task.
- `judge_latency_ms` on each trial row; `metrics` prints a time line; the dashboard shows agent time,
  judge time, wall time and the five slowest tasks.
- Pattern checks run in a child process under a time limit (default 5 seconds, `--check-timeout`).
  A time-out is a check error. After any check error the remaining checks of the trial still run.
- `install.sh`: installs with `uv`, else `pipx`, else `pip`.

Roles: Sonnet wrote the tests (67 new, two older key sets updated), Opus wrote the code, the
verifier ran the gate and the real-data checks and changed neither.

Verified by the verifier:

- Gate: ruff, format and mypy clean; 746 of 746 tests pass on Python 3.11.7 and on Python 3.13.14.
- Dashboard built from six real sets (26 runs): 99 KB, 0 web links, data matches the saved runs.
- The pattern `(a+)+$` on thirty `a` then `b` with a 2 second limit: `grade-traces` returned in 2.2
  seconds, that check counted as 1 error (`check_timeout`), the next check was still graded.
- A 50-task set built from real conversations (kept outside this repository), one trial per task,
  run twice: 18 of 44 and 19 of 43 graded trials passed, 6 and 7 errors, noise floor 0.111.

Known gaps:

- The time limit reads the child process with `select`, so it does not work on Windows.
- Runs made before this step have no judge time.
- The summary table is wider than a normal page and scrolls sideways.
- `install.sh` was checked for syntax and content but not run on a clean machine.

## Step 10: tabbed dashboard (24 Dec 2026)

Why: the owner found the one long dashboard page hard to use and asked for separate tabs and a page
that can be worked with, not only read.

Built (SPEC section 14, commit df3ca9b):

- `dashboard` shows five tabs: Overview, Runs, Compare, Tasks, Time. The open tab follows the address
  hash, so it can be linked and survives a reload.
- A run comparison with two pickers, filters on the task grid (text, health flag, tag, failing in
  the latest run), sortable run table, and a warnings list per suite with fixed codes.
- Still one self-contained file with no network, no conversation text and no held-out task names.

Roles: a spec author wrote SPEC section 14. An independent test author wrote the tests before the
code. An independent implementation author wrote `src/` and did not change the tests. The
orchestrator ran the gate and changed neither.

Known gap: the page was still organised around the tool's own words, which the next step changed.

## Step 11: agent-first dashboard, baseline run, eval wording (24 Dec 2026)

Why: the owner opened the tabbed page and could not read it. The page now starts from one question:
"I changed my agent; did the change help?"

Built (SPEC section 15, commit e0868c5):

- `--set` takes `DIR`, `NAME=DIR` or `AGENT/NAME=DIR`, so one page can hold several agents.
- `baseline [RUN_ID] [--clear] --set DIR` marks a complete eval run in `baseline.json`. The page
  compares the latest complete eval run with the baseline by default (the "default pair").
- The page order is the verdict, the changes, whether to trust the number, then details. New data:
  health counts, agreement with human labels, held-out trials graded.
- Wording on the page and in `--help` follows the owner's eval notes: evaluation suite, eval run,
  task, trial, grader, model judge, trial with no verdict, everyday part, held-out part. Command
  names, option names, file names and JSON keys did not change.

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 882 of 882 tests pass on Python 3.11 and on Python 3.13; ruff, format and mypy clean.

## Step 12: local app (24 Dec 2026)

Why: the owner said the page had too much text and too little emphasis on the numbers, and that it
should be something reused, not written once.

Built (SPEC section 16, commit 31b9db3):

- `app`: a local web server from the standard library, bound to `127.0.0.1` only, read-only, GET
  only. `/api/data` is built from the suite directories at each request, so a new eval run shows
  after a refresh.
- `--config FILE`: a workspace file naming the agents and their suites, on `app` and `dashboard`.
- `coverage.json`: an optional declaration of categories and tags, shown as covered of total.
- Views: Overview, History, Tasks, Graders, Eval runs. One pair picker (before and after) in the top
  strip. Numbers lead and the explaining paragraphs are gone.
- `dashboard` still writes one file, now the same app with a snapshot of the data embedded.

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 991 of 991 tests pass.

## Step 13: trial drill-down and the judge record (25 Dec 2026)

Why: the owner asked to open one eval run and see the task, the conversation of a trial, and what
each grader and model judge decided and why. Until then the app showed counts only.

Built (SPEC section 17, commits f926a8a and a262599):

- Two new read routes of the app: `/api/run` and `/api/trial`. Conversation text and grader reasons
  are served only on these routes, one eval run or one trial at a time. `/api/data` and the
  snapshot still hold none. Held-out tasks give counts only on `/api/run` and 403 on `/api/trial`.
  Any request whose `Host` header is not `127.0.0.1` or `localhost` with the served port gets 403.
- The model judge socket may return an optional `raw` field. `run` and `rejudge` save every judge
  call that returned a response in `judge.jsonl` in the eval run folder.
- The Eval runs view shows one eval run's tasks and a trial's graders, conversation and task.
- Layout fix a262599: the task table in the drill-down no longer clips columns.

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 1,325 of 1,325 tests pass.

## Step 14: eval run list, run page, task side panel (25 Dec 2026)

Why: the owner found the Eval runs view confusing with three levels stacked on one page, and chose a
layout from wireframes.

Built (SPEC section 18, commit 31b5deb). Page only; no command, route or data change:

- The base screen is only the list of eval runs. Choosing one opens a run page with its settings,
  a strip of numbers and the task table.
- Choosing a task opens a side panel with its trials. Choosing a trial shows its graders,
  conversation and task in that panel.
- The address hash holds run, task and trial. The browser back button and the Escape key step back
  one level.

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 1,463 of 1,463 tests pass on Python 3.11. Python 3.13 was covered by the step 15 gate, not run
separately for this step.

## Step 15: Triana mark, fonts, palette, icons (25 Dec 2026)

Why: the owner approved the step 14 layout and asked for the brand mark, fonts and palette, and for
icons that do not look like a default template.

Built (SPEC section 19, commit 8000427). Page only:

- The Triana mark in the side bar and as the page icon.
- Three font families embedded as WOFF2 `data:` URIs, so the page still makes no network request.
  The font files and the script that embeds them are under `src/triana_evals/assets/fonts/`.
- One icon set (Phosphor Icons, regular weight) inlined as SVG for every icon; no emoji or text
  glyph stands in for an icon.
- The brand palette, with state text colours chosen so text keeps a contrast of at least 4.5 to 1
  (the brand's own pass and warning colours measured 4.21 and 3.76 on their backgrounds).
- `THIRD_PARTY_NOTICES.md` lists the fonts (SIL Open Font Licence 1.1) and the icons (MIT).

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 1,592 of 1,592 tests pass on Python 3.11 and on Python 3.13.

## Step 16: release fixes from the second blind trial (25 Dec 2026)

Why: a second blind trial (a fresh coding agent with only `AGENT.md`) judged three planted releases
correctly, and its friction log showed places where the tool broke its own promises or misled. The
owner asked for all of them fixed before a first release.

Built (SPEC section 20, commits 4127635, f933df5, b3642d1, and the SPEC 20.9 commit that updates
this entry):

- `run` and `run --resume` scrub what they save, after grading: the transcript, grader reasons,
  `judge.jsonl` and error details. `--scrub-field NAME` and `--no-scrub` on `run`; the manifest
  gains `scrubbed` and the sorted `scrub_fields`; a resume with the other setting or a different
  set of field names is refused, and a manifest from before this step resumes as not scrubbed.
  `rejudge` copies the setting and the field names, and warns once when a saved reply holds a
  placeholder. The app marks an eval run that is not scrubbed.
- `diff`, `tasks health` and `metrics` leave out held-out task ids unless `--include-held-out` is
  given, and count what they left out under `withheld`. In `diff` this covers the flip lists, the
  per-task rows of both sides and `only_a` / `only_b` (SPEC 20.9).
- The default pair is never a re-judged copy and prefers a run with a different agent.
- `tasks health` and the app's health counts leave out re-judged copies; `tasks health --label`.
- The judge socket may report `cost_usd`. Trial rows gain `judge_cost_usd`; `metrics` and
  `/api/data` give the run's judge cost beside the agent cost. The run page shows the total cost
  with both parts, and a wall time tile.
- `diff` gives `call` (`better`, `worse` or `cannot tell`) on its first line.
- The side bar shows the workspace title only when it is not the default title.
- `install.sh` falls back to a private virtual environment and a link in `~/.local/bin` instead of
  `pip install --user`, which an externally managed Python refuses.

Roles: spec author, independent test author, independent implementation author, orchestrator gate.

Gate: 1,686 of 1,686 tests pass on Python 3.11 and on Python 3.13; ruff, format and mypy clean.

Verified by the verifier, outside the tests:

- Install script with an empty home folder and a bare `PATH` on macOS: Python 3.9 only is refused
  with a clear error; with `uv` it installs and the installed command adds a task, runs, builds the
  page and serves the app; with neither `uv` nor `pipx` the new fallback builds its environment,
  links the command and the command runs, also when installed a second time. Before the fix that
  last case failed on an externally managed Python. Not tested: `pipx`, Linux, Windows.
- A reply holding a made-up email: saved as `[email]`, manifest `scrubbed: true`.
- On the second blind trial's 13 eval runs: `diff` of the baseline and a candidate starts
  `call: cannot tell` (difference -0.143, interval -0.381 to 0.095) and names no held-out task;
  the default pair is the baseline and the latest eval run of another agent label (before: two
  baselines); `tasks health --label` counts 3 eval runs where all labels count 10.

Not verified: the page changes were not looked at in a browser.
