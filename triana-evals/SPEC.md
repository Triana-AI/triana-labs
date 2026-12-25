# Triana Evals: build contract

Status: accepted build contract for the first version. Test authors and implementation authors both
work from this file. If something here is unclear or contradictory, stop and report it; do not invent
product meaning.

## 1. What it is

A small command-line tool for teams that already have conversation traces from a conversational
agent. It runs a task set against the agent, saves every run, compares any two runs, keeps the task
set healthy, and grades live traces with the same checks.

- **No model calls of its own.** Every place that needs intelligence is a *socket*: a shell command
  the user supplies.
- **The file formats are the product.** Every file carries `"schema": "triana-evals/1"`.
- **Deterministic code owns** identity, set version, denominators, arithmetic and comparability.
- **Unknown is not pass.** A trial that broke for an infrastructure reason is recorded as an error,
  never as a pass or a fail, and is reported separately in every count.

## 2. Package

- Directory `triana-evals/` at the repository root. Python package `triana_evals` under
  `triana-evals/src/`. Console script `triana-evals` (also `python -m triana_evals`).
- Python `>=3.11`. One runtime dependency: `pydantic>=2,<3`. Dev: `pytest`, `ruff`, `mypy` (strict).
- Managed with `uv`. Tests in `triana-evals/tests/`. Tests use made-up fixtures only.
- Modules: `formats.py`, `store.py`, `sockets.py`, `checks.py`, `runner.py`, `metrics.py`,
  `scrub.py`, `adapters/` (one file per import format), `cli.py`.
- No network, no model SDKs, no import from `triana-labs`, `triana-core` or `triana-backend`.
- Verification gate, run from `triana-evals/`:
  `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q`

## 3. Layout on disk

```
<set>/                    the eval set directory, passed as --set
  tasks/<id>.json         one task
  CHANGELOG.jsonl         one line per add, edit, retire, graduate or split
  labels.jsonl            human grades
  noise_floor.json        one entry per set version and judge
  runs/<run-id>/
    manifest.json
    trials.jsonl          one row per graded trial
    errors.jsonl          one row per trial that broke for an infrastructure reason
    transcripts/<task_id>__<trial>.json
<traces>/                 imported traces, one file per trace: <id>.json
```

All JSON files are written with sorted keys and UTF-8, one trailing newline. `.jsonl` files are
append-only.

## 4. Formats

Unknown fields are rejected (pydantic `extra="forbid"`). A file whose `schema` is not
`triana-evals/1` is rejected with a clear error and exit code 2.

**Message** `{role, text, tool_calls}`: `role` is `user`, `assistant`, `tool` or `system`. `text` is
a string (may be empty). `tool_calls` is a list of `{name, arguments, result}`; `arguments` is an
object, `result` is any JSON value or null. `time` is an optional ISO string.

**Trace** `{schema, id, messages, source, scrubbed}`: `source` is a free string naming the adapter
and origin; `scrubbed` is a boolean. Optional `meta` object for adapter-specific facts (for example
an external reward).

**Task** `{schema, id, kind, conversation, scenario, context, checks, tags, split, source_trace,
status}`:
- `id`: `[a-z0-9][a-z0-9._-]*`.
- `kind`: `replay` or `scenario`. A `replay` task holds `conversation` (list of messages; the last
  message has role `user`) and the agent produces the next reply. A `scenario` task holds `scenario`
  (object) and no conversation. Only `replay` runs in this version; `run` records a `scenario` task
  as an error with reason `scenario_not_supported`.
- `context`: optional object passed to the agent socket unchanged.
- `checks`: list of Check; at least one.
- `tags`: list of strings. `split`: `tune`, `held_out` or `regression` (default `tune`).
- `source_trace`: optional trace id. `status`: `active` or `retired` (default `active`).

**Check** `{id, kind, scope, ...arguments}`: `id` is unique inside a task. `scope` is `reply` (the
agent's new reply and its tool calls only) or `conversation` (the whole conversation including the
new reply). Kinds and arguments:

| Kind | Arguments | Passes when |
|---|---|---|
| `contains` | `value`, `case_sensitive` (default false) | the text contains `value` |
| `not_contains` | `value`, `case_sensitive` (default false) | the text does not contain `value` |
| `regex` | `pattern` | `re.search(pattern, text)` matches |
| `tool_called` | `name`, optional `arguments` (subset match), optional `times` | the tool was called (exactly `times` times if given) with arguments containing the given subset |
| `tool_not_called` | `name` | the tool was not called |
| `tool_order` | `names` (list) | the named tools were called in that relative order |
| `max_turns` | `value` | the number of assistant messages in the conversation is `<= value` |
| `state` | `expect` (object) | every key in `expect` equals the same key in the agent socket's `end_state` (dotted keys walk nested objects) |
| `judge` | `question` | the judge socket returns `pass` |

"The text" is, for scope `reply`, the new reply's text; for scope `conversation`, every message's
text joined with newlines, each line prefixed by `role: `. Tool calls considered are, for `reply`,
the new reply's; for `conversation`, all of them in order.

A check result is `pass`, `fail` or `error`. `error` carries a `reason` string. It happens when:
`state` is used and the agent returned no `end_state`; `judge` is used and no judge socket was
given, or the judge socket failed; a `regex` pattern does not compile.

**Trial row** `{schema, run_id, task_id, trial, grade, checks, cost_usd, latency_ms, turns, triage}`:
`trial` counts from 0. `grade` is `pass` when every check passed, `fail` when at least one failed and
none errored. `checks` is a list of `{id, result, reason}`. `cost_usd` and `latency_ms` are numbers
or null. `triage` is null until set. If any check result is `error`, or the agent socket failed, the
trial gets no trial row; it gets an **error row** `{schema, run_id, task_id, trial, reason, detail}`
in `errors.jsonl`.

**Run manifest** `{schema, run_id, set_version, agent_label, git_commit, sockets, k, note,
task_ids, started_at, ended_at, status}`: `sockets` is `{agent, judge, user}`, each null or
`{command, identity}` where `identity` is the first 12 hex characters of the SHA-256 of the command
string. `git_commit` is the current commit of the working directory or null. `status` is `running`
or `complete`.

**Changelog line** `{schema, time, task_id, action, reason, set_version_before,
set_version_after}`: `action` is `add`, `edit`, `retire`, `graduate` or `split`.

**Label** `{schema, target, check_id, grade, who, time}`: `target` is `<run_id>/<task_id>/<trial>`
for a trial or `trace:<trace_id>` for a trace. `grade` is `pass` or `fail`.

**Set version.** The first 12 hex characters of the SHA-256 over the canonical JSON (sorted keys,
no whitespace) of all tasks with `status: active`, sorted by id, joined by newlines. A set with no
active tasks has the version of the empty string. Retiring, adding or editing a task changes it.

## 5. Sockets

A socket is a shell command. Triana Evals writes one JSON object to its standard input and reads one
JSON object from its standard output. Standard error is captured for the error detail.

Request to the `agent` socket:
`{schema, socket: "agent", trial_id, reset, task_id, context, messages}`. `trial_id` is
`<run_id>/<task_id>/<trial>`. `reset` is `true` on the first call of every trial.

Response: `{reply, tool_calls, cost_usd, latency_ms, end_state}`. Only `reply` (string) is required.

Request to the `judge` socket: `{schema, socket: "judge", question, text}`.
Response: `{grade: "pass" | "fail", reason}`.

A socket call fails when the command exits non-zero, exceeds the timeout (`--timeout`, default 120
seconds), prints something that is not a JSON object, or omits a required field. A failed call is
not retried unless `--retries N` is given (default 0). Each attempt is counted; a trial that
succeeds on a retry is graded normally and its error attempts are not written to `errors.jsonl`.
Error reasons: `socket_exit`, `socket_timeout`, `socket_bad_json`, `socket_bad_shape`.

## 6. Commands

Every command takes `--set DIR` unless noted. Exit code 0 on success, 2 on bad input, 1 on any other
failure. Commands print human-readable text by default and one JSON object with `--json`.

| Command | Behaviour |
|---|---|
| `tasks add FILE --reason TEXT` | Validates the task file, copies it to `tasks/<id>.json`, writes a changelog line. Refuses an id that already exists. |
| `tasks edit FILE --reason TEXT` | Replaces an existing task of the same id. Refuses an unknown id. |
| `tasks retire ID --reason TEXT` | Sets `status: retired`. |
| `tasks list [--split S] [--tag T] [--all]` | Lists active tasks (all with `--all`), and prints the set version. |
| `tasks split --held-out FRACTION --seed N --reason TEXT` | Assigns `tune` or `held_out` at random within each tag group (a task's group is its sorted tags joined by a comma). Tasks in `regression` are left alone. Deterministic for a given seed and task set. Never reads runs or scores. |
| `tasks health` | Reads saved runs of the current set version. Flags per task: `always_pass` (every graded trial passed, at least 2 runs), `half_pass` (pass rate from 0.3 to 0.7 inclusive over at least 4 graded trials), `never_run`, `always_fail`. |
| `tasks graduate --reason TEXT` | Moves `always_pass` tasks in `tune` to `regression`. |
| `run --agent CMD [--judge CMD] --k N --label TEXT [--note TEXT] [--run-id ID] [--split S] [--timeout S] [--retries N]` | Runs every active task (in the split if given) `k` times. Writes manifest, trial rows, error rows and transcripts. |
| `run --resume RUN_ID --agent CMD ...` | Continues a run: skips every (task, trial) that already has a trial row; retries those that only have error rows or nothing. |
| `metrics RUN_ID` | Prints the metrics of section 7 for one run, overall and per split. |
| `diff A B [--save-noise-floor]` | Compares two runs (section 7). |
| `import --adapter NAME --in PATH --out TRACES_DIR [--scrub-field NAME ...]` | Turns an export into trace files. Scrubs first (section 8). No `--set` needed. |
| `grade-traces --traces DIR --checks FILE [--judge CMD] [--out FILE]` | Applies `conversation`-scope checks from a JSON file (a list of Check) to every trace. Prints the failure rate per check and overall, with denominators, and lists failing trace ids. Checks with scope `reply` are rejected. No `--set` needed. |
| `label TARGET CHECK_ID GRADE --who NAME` | Appends a label. |
| `agree [--run RUN_ID] [--graded FILE]` | For each check id: how many labelled targets, how many where the check's result equals the human grade, and the two error kinds (check failed but human passed; check passed but human failed). `--graded` reads the output file of `grade-traces`. |
| `show RUN_ID [--task ID] [--include-held-out]` | Prints failed trials with their transcripts. Refuses to print trials of `held_out` tasks unless `--include-held-out` is given; it says how many were withheld. |
| `triage RUN_ID TASK_ID TRIAL BUCKET` | Records one of `agent_gap`, `grader_disagreement`, `harness`, `bad_task`, `chance` on a failed trial row. This rewrites `trials.jsonl` in place and is the only command that does. |

Runs are never edited after `status: complete`, except for `triage`.

## 7. Metrics

All metrics are computed over **graded** trials. Errors are reported beside them as a count and are
never in a denominator of a pass rate.

- **Mean pass rate**: passed trials divided by graded trials, with both numbers shown.
- **Per-task pass rate**: for each task, passed over graded trials.
- **pass@k**: the mean over tasks of `1 - C(n-c, k)/C(n, k)`, where the task has `n` graded trials
  and `c` passes. Tasks with `n < k` are left out and counted as `tasks_excluded`.
- **pass^k**: the mean over tasks of `C(c, k)/C(n, k)`, same exclusion rule. Never `rate ** k`.
- **Interval on the mean pass rate**: a 95% Wilson score interval on passed over graded trials. It is
  labelled `wilson_trials` and the output says that trials of one task are not independent, so the
  true interval is wider.
- **Guardrails**: total and mean `cost_usd`, mean `latency_ms`, mean `turns`, over trials that
  reported them, with the count that reported.

`diff A B` reports, for the tasks both runs graded (the shared tasks):

- each metric for both runs, overall and for `tune`, `held_out` and `regression` separately;
- the **paired difference**: for each shared task `d = rate_B - rate_A`; the mean of `d`, and a 95%
  interval `mean ± t * sd / sqrt(m)` over the `m` shared tasks, using Student's t (a built-in table
  for 1 to 30 degrees of freedom, 1.96 above). With fewer than 2 shared tasks the interval is null;
- tasks that **flipped**: `pass_to_fail` (rate 1.0 in A and below 1.0 in B), `fail_to_pass` (below
  1.0 in A and 1.0 in B), and for each the two rates;
- the **noise floor** for the set version if one is stored, and whether the absolute mean paired
  difference is `inside` or `outside` it; `unknown` when none is stored;
- the `note` of each run;
- failures by triage bucket for each run, counting untriaged failures as `untriaged`;
- **warnings** when the set versions differ, when the judge socket identity differs, or when `k`
  differs. The comparison still runs on shared tasks.

`diff A B --save-noise-floor` requires the same set version and the same `agent_label` in both runs
(else exit 2). It stores `{set_version, value, run_a, run_b, time}` in `noise_floor.json`, where
`value` is the absolute mean paired difference. A stored value for the same set version is replaced
and the replacement is noted in the output.

## 8. Import and scrub

`scrub.py` replaces, in every message text and in string values of tool-call arguments and results:
email addresses with `[email]`, phone numbers (7 or more digits allowing spaces, dashes, dots,
parentheses and a leading `+`) with `[phone]`. With `--scrub-field NAME`, any object key equal to
`NAME` anywhere in tool-call arguments, results or trace `meta` has its value replaced by
`[scrubbed]`. Traces are written with `scrubbed: true`. Scrubbing runs before anything is written.

Adapters:

- `chat-jsonl`: one conversation per line: `{"id": ..., "messages": [{"role", "content" or "text",
  "tool_calls"?}], "meta"?: {...}}`. A missing id becomes `line-<n>`.
- `tau2`: a directory holding `tasks/<n>/attempts/<attempt>/tau2-results.json`. Each file has
  `simulations[]` with `task_id`, `trial`, `messages[]` (`role`, `content`, `tool_calls` possibly
  null, each `{id, name, arguments}`), and `reward_info.reward`. Messages with role `tool` carry the
  result of the tool call with the matching `id`; the adapter folds each result into the matching
  call's `result` and drops the `tool` message. One trace per simulation, id
  `tau2-<task_id>-<trial>`, with `meta: {"reward": <float>, "task_id": <str>}`. The `info` block,
  which may hold endpoint settings, is never copied.

A malformed input line or file stops the import with exit code 2 and names the line or file.

## 9. Build steps

Each step is one slice: tests first, then implementation, then a commit.

1. Formats, task store, set version, changelog: `tasks add / edit / retire / list`.
2. Sockets, replay run, code checks (all kinds except `judge`), saved runs, resume: `run`.
3. Metrics, `diff`, noise floor: `metrics`, `diff`.
4. Import with scrub, `grade-traces`: `import`, `grade-traces`.
5. Judge check, `label`, `agree`, `show`, `triage`, `tasks split`, `tasks health`,
   `tasks graduate`.

Out of scope: scenario runs and the user socket, a demo command, Langfuse and LangSmith adapters,
dashboards, any hosted service.

## 10. Clarifications

These settle questions raised while the tests were written. They are part of the contract.

- `--set DIR` and every other option may appear anywhere after the subcommand words.
- `tasks add` creates the set directory and `tasks/` when missing. Reading commands on a missing or
  empty set directory behave as for an empty set.
- A check's `scope` defaults to `reply`. A task's `tags` defaults to `[]`. A message's `tool_calls`
  defaults to `[]`.
- A `replay` task must not carry a non-null `scenario`; a `scenario` task must not carry a non-null
  or non-empty `conversation`.
- Stored task files are written in full, with every field present and defaults filled in (null for
  absent optional fields).
- `tasks edit` may change anything except the id, including `status`. `tasks retire` on a task that
  is already retired exits 2. `tasks add` with the id of a retired task exits 2.
- The set version joins the canonical task strings with a single `\n` and no trailing newline.
  Filters on `tasks list` never change the reported set version.
- All timestamps are UTC, ISO 8601, to the second, ending in `Z`.
- A malformed JSON input file exits 2. Error messages go to standard error and name the problem.

### Clarifications for `run` (step 2)

- Tasks run in id order, trials in order, one at a time. The manifest is written first with
  `status: running` and `ended_at: null`, and rewritten at the end with `status: complete`.
- Without `--run-id` the id is `<YYYYMMDD>-<HHMMSS>-<label>` in UTC, with every character of the
  label outside `[a-z0-9._-]` replaced by `-`. A run id must match `[A-Za-z0-9][A-Za-z0-9._-]*`.
- `run` prints a short summary. With `--json` it prints
  `{run_id, graded, passed, failed, errors}`.
- A selection with no active task (empty set, only retired tasks, or an empty split) exits 2.
- `max_turns` and `state` ignore `scope`.
- The agent response's `tool_calls` have the same shape as a message's; `result` may be absent.
- `turns` in a trial row is the number of assistant messages in the conversation including the new
  reply.
- A transcript file is `{schema, run_id, task_id, trial, messages, end_state}`, where `messages` is
  the task conversation followed by the new assistant message.
- An error caused by a check has `reason: check_error`; `detail` names the check id and one of
  `state_missing_end_state`, `judge_socket_missing`, `judge_socket_failed`, `regex_invalid`. If a
  trial has both a failed check and an errored check it is an error.
- `errors.jsonl` is append-only, also across `--resume`. A (task, trial) counts as an error only
  while it has an error row and no trial row.
- `run --resume RUN_ID` takes `k`, label, note, split and the task list from the manifest; the same
  options given again are accepted and ignored. If the current set version differs from the
  manifest's, it exits 2. `--agent`, `--judge`, `--timeout` and `--retries` are taken from the
  command line.

### Corrections after step 2 verification

Found by the verifier after step 2. They are tested and implemented with step 3.

- `state` compares JSON values strictly by type: `1` does not equal `true`, and `1` does not equal
  `"1"`. `1` and `1.0` are equal. A dotted key that is missing is a fail.
- The default run id lower-cases the label before replacing characters outside `[a-z0-9._-]`.
- `run --resume` exits 2 when the `--agent` command's identity differs from the manifest's agent
  identity, or when the judge identity differs (a judge given where the manifest has none, or the
  reverse, also counts as different). One run is one agent.
- Unknown top-level fields in a socket response are ignored, not rejected. Known fields are still
  type-checked.

### Clarifications for `metrics` and `diff` (step 3)

A **metrics block** is:

```
{tasks, graded, passed, errors, mean_pass_rate, wilson_trials: [low, high], k, pass_at_k,
 pass_hat_k, tasks_excluded,
 per_task: [{task_id, graded, passed, errors, rate}],
 guardrails: {cost_usd_total, cost_usd_mean, cost_reported, latency_ms_mean, latency_reported,
              turns_mean, turns_reported}}
```

- `tasks` is the number of tasks in the block that have at least one graded trial or one error.
  `errors` counts (task, trial) pairs that have an error row and no trial row.
- `k` is the run's `k`. `pass_at_k` and `pass_hat_k` use it.
- Any rate or mean with nothing under it is `null` (`mean_pass_rate` and `wilson_trials` with 0
  graded trials; `rate` for a task with 0 graded trials; `pass_at_k` and `pass_hat_k` when every
  task is excluded; a guardrail mean with 0 reporting trials). `cost_usd_total` is then 0.
- `per_task` is sorted by task id.
- The Wilson interval uses z = 1.96.
- A task's split is read from its current task file (retired tasks keep their file). A task whose
  file no longer exists appears in `overall` only.

`metrics RUN_ID --json` prints
`{run_id, set_version, agent_label, k, status, overall: <block>, splits: {tune: <block>, held_out:
<block>, regression: <block>}}`. A run id that does not exist exits 2. A run whose status is
`running` is still reported, and the text output says it is incomplete.

`diff A B --json` prints:

```
{a: {run_id, agent_label, note, set_version, overall: <block>, splits: {...}},
 b: {same},
 shared_tasks: <count>, only_a: [task ids], only_b: [task ids],
 paired: {m, mean, low, high},
 flips: {pass_to_fail: [{task_id, rate_a, rate_b}], fail_to_pass: [{task_id, rate_a, rate_b}]},
 noise_floor: {value, verdict},
 triage: {a: {<bucket>: count, ...}, b: {...}},
 warnings: [codes]}
```

- The blocks under `a` and `b` are computed over the shared tasks only: tasks with at least one
  graded trial in both runs. `only_a` and `only_b` list tasks graded in one run only.
- `paired.low` and `paired.high` are null when `m < 2`. When `m >= 2` and every `d` is equal, the
  interval has zero width.
- Student's t, two-sided 95%, by degrees of freedom 1 to 30: 12.706, 4.303, 3.182, 2.776, 2.571,
  2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093,
  2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042. Above 30: 1.96. The
  standard deviation is the sample one (divide by `m - 1`).
- `noise_floor.value` is the stored value for B's set version or null. `verdict` is `inside` when
  `abs(paired.mean) <= value`, `outside` when greater, `unknown` when no value is stored or the two
  runs have different set versions.
- `triage` counts failed trials on shared tasks by bucket, with `untriaged` for null.
- Warning codes: `set_version_differs`, `judge_differs`, `k_differs`, `run_incomplete` (either run
  has status `running`).
- `noise_floor.json` is `{schema, entries: {<set_version>: {value, run_a, run_b, time}}}`.
  `--save-noise-floor` also exits 2 when either run is incomplete. It prints, and reports in
  `--json` as `noise_floor_saved: {value, replaced}`, whether an older value was replaced.

More for step 3:

- A task with fewer than `k` graded trials, including 0, is counted in `tasks_excluded`.
- `run` exits 0 when it completes, even if every trial was an error.
- `triage` in `diff` always lists the five buckets and `untriaged`, with 0 where there is none.
- Flip lists are sorted by task id.
- `noise_floor.value` is null when the two runs have different set versions.
- Strict comparison in `state` applies at every depth of nested objects and lists.

### Clarifications for `import` and `grade-traces` (step 4)

- `import` creates `--out` when missing. Importing an id that already exists there overwrites that
  file. Two conversations with the same id in one import exit 2 and write nothing.
- `import --json` prints `{"adapter", "out", "traces": <count>, "ids": [...]}`; `source` in each
  trace is `<adapter>:<input path>`.
- `chat-jsonl`: blank lines are skipped; `line-<n>` counts lines from 1; a message with neither
  `content` nor `text` is malformed.
- `tau2`: unknown fields on simulations and messages are ignored. A null or missing `content`
  becomes the empty string. The `tool` message's own `id` names the call it answers; its `content`
  is kept as a plain string in `result`. A `tool` message with no matching call is malformed.
- Scrub order: emails first, then phones. Message `meta` values are scrubbed only by
  `--scrub-field`. There is no switch to turn scrubbing off.
- `grade-traces` exits 0 when it ran, whatever the failure rate. A `judge` check without `--judge`
  gives that check the result `error` on every trace (counted apart, never as pass or fail). An
  empty or missing traces directory exits 2. Only `*.json` files in the directory are read.
- `grade-traces --json` and the `--out` file hold
  `{"schema", "traces": <count>, "checks": [{"id", "graded", "failed", "errors", "failed_traces": [...]}],
  "overall": {"graded", "failed"}}`, where `overall` counts traces that failed at least one check
  over traces with at least one graded check.

### Correction after step 4 verification: the phone rule

The section 8 phone rule (7 or more digits) is replaced. On real traces it turned order numbers,
product ids, dates and decimals into `[phone]`, which destroys the tool-call arguments that checks
read. New rule. A phone number is one of:

1. A leading `+` followed by 8 to 15 digits, with single spaces, dashes, dots or parentheses
   allowed between digits (`+1 415 555 0100`, `+14155550100`, `+44 (20) 7946-0958`).
2. Three or more digit groups, 10 to 15 digits in total, each pair of groups separated by exactly
   one space, dash or dot; the first group may be wrapped in parentheses followed by an optional
   space (`415-555-0100`, `(415) 555-0100`, `415.555.0100`, `98765 43 210`).

A match must not touch a letter, digit, `#` or `_` on either side. Not phone numbers, kept as they
are: a bare run of digits of any length (`4155550100`, `1234567`), dates (`2026-12-24`), decimals
(`12.345678901234`), two-group numbers (`99999 99999`), and ids such as `#W2378156`.
Known limit: an unformatted phone number without `+` is not scrubbed; use `--scrub-field` for
fields that hold one.

### Clarifications for step 5

- `agree --json`: `{"labels": <count used>, "checks": [{"id", "labelled", "agree",
  "check_fail_human_pass", "check_pass_human_fail"}]}`, checks sorted by id. When one target and
  check has several labels, the latest line wins. A label whose target has no result for that check
  is not counted. With `--graded FILE`, a trace not listed in a check's `failed_traces` counts as
  passed by that check. `agree` with neither `--run` nor `--graded` exits 2.
- `label` checks the target's shape only, not that it exists.
- `triage` refusals (unknown run, task or trial; a passing trial; an error-only trial) exit 2 and
  write nothing. Triaging an already triaged trial replaces the bucket.
- `show` exits 0 when every failed trial is withheld. Held-out status is read from the current task
  file. `show --json`: `{"run_id", "trials": [...], "withheld": <count>}`.
- `tasks split`: within a tag group of n active tasks not in `regression`, exactly
  `floor(n * fraction + 0.5)` become `held_out` and the rest `tune`. Retired and `regression` tasks
  are not touched. One changelog line per task whose split changed, action `split`. A fraction
  outside 0 to 1 exits 2.
- `tasks health --json`: `{"set_version", "runs": <count>, "tasks": [{"id", "split", "graded",
  "passed", "flags": [...]}]}`. Only complete runs of the current set version count. `always_pass`
  and `always_fail` both need graded trials in at least 2 such runs.
- `tasks graduate` exits 0 and writes no changelog line when nothing qualifies; otherwise one
  changelog line per moved task, action `graduate`.
- A split or graduate changes task files, so the set version changes and earlier runs no longer
  count for `health` or the noise floor. This is intended: scores are tied to the exact set.
- A judge response without `reason` is valid; the stored reason is the empty string.

## 11. Judge pinning, refusal and re-judge (step 7)

Why: the judge is the measuring instrument. A judge identity that only hashes the command string
cannot see a new model or a new prompt behind the same command, and two runs graded by different
judges do not measure the same thing. This section overrides earlier text where they differ.

### Judge lock

- `run`, `run --resume`, `grade-traces` and `rejudge` accept `--judge-lock FILE`. Giving
  `--judge-lock` without `--judge` exits 2.
- The lock file is a JSON object: `{schema, provider, model, model_version, prompt_file, settings,
  upgrade_policy}`. `provider`, `model`, `model_version` and `prompt_file` are non-empty strings.
  `settings` is an object (may be empty). `upgrade_policy` is a string or null and may be absent.
  Unknown fields are rejected. A missing, malformed or wrong-schema lock file exits 2.
- `prompt_file` is a path relative to the directory of the lock file. The tool reads that file and
  computes the SHA-256 of its bytes. A missing prompt file exits 2.
- The **stored lock** is `{provider, model, model_version, prompt_sha256, settings,
  upgrade_policy}`, where `prompt_sha256` is the full 64 hex characters and `upgrade_policy` is null
  when absent. The path of the prompt file is not stored.
- A socket reference is now `{command, identity, lock}`. `lock` is the stored lock, or null when no
  lock was given. It is always null for the agent. A manifest written before this section, with no
  `lock` key, still loads and reads as `lock: null`.
- Judge identity with a lock: build one string from the command string, then one `\n`, then the
  canonical JSON of the stored lock (the same canonical form the set version uses: sorted keys, no
  whitespace). The identity is the first 12 hex characters of the SHA-256 of that whole string.
  Without a lock it is unchanged: the hash of the command string.
- `settings` is required in the lock file; a lock file without it exits 2.
- So the identity changes when the command, the model, the model version, the prompt file's bytes,
  the settings or the upgrade policy change. `run --resume` already exits 2 on a different judge
  identity; that now covers a changed lock or a changed prompt file.
- `grade-traces --json` (and its `--out` file) gains a top-level key `judge`: null when no judge was
  given, else the socket reference `{command, identity, lock}`.

### `diff` refuses to compare across judges

- When the two runs' judge identities differ (a judge in one run and none in the other also
  counts), `diff A B` exits 2. The message on standard error names both identities (`none` for no
  judge) and mentions `rejudge` and `--allow-judge-mismatch`.
- `diff A B --allow-judge-mismatch` compares as before and keeps the warning `judge_differs`.
- `diff A B --save-noise-floor` exits 2 when the judge identities differ, also with
  `--allow-judge-mismatch`. Nothing is stored.
- New warning `judge_unpinned`: at least one of the two runs has a judge whose `lock` is null. A run
  with no judge at all does not cause it.

### `rejudge`

`rejudge RUN_ID --run-id NEW_ID --judge CMD [--judge-lock FILE] [--timeout S] [--retries N]`
grades the saved transcripts of a finished run again and writes the result as a new run. It never
calls an agent socket.

- Exit 2 when: the source run does not exist; its status is not `complete`; the current set version
  differs from the source manifest's; `NEW_ID` is not a valid run id or already exists; `--run-id`
  or `--judge` is missing.
- For every task id in the source manifest, in id order, and every trial from 0 to `k - 1`:
  - If the source run has a transcript for it: every check of the task (as stored in the set now) is
    evaluated on the transcript's messages and `end_state`, with the new judge. The result is a
    trial row, or an error row with reason `check_error`, by the same rules as `run`. `cost_usd` and
    `latency_ms` are copied from the source trial row when the source has one, else null. `turns` is
    counted from the transcript. `triage` is null. The transcript is copied into the new run with
    `run_id` set to `NEW_ID`.
  - If the source run has no transcript for it: the source's last error row for that (task, trial)
    is copied with `run_id` set to `NEW_ID`. If the source has no error row either, an error row
    with reason `no_transcript` is written.
- The new manifest copies `set_version`, `agent_label`, `k`, `note`, `task_ids` and `sockets.agent`
  from the source. `sockets.judge` is the new judge. `git_commit` is the current commit.
  `started_at` and `ended_at` are the time of the re-judge. `status` is `complete`.
- The run manifest gains `rejudged_from`: the source run id for a re-judged run, null otherwise. A
  manifest without the key still loads and reads as null.
- The source run is not changed in any way.
- Output: a short summary. With `--json`: `{run_id, rejudged_from, graded, passed, failed, errors}`.
- The text output of `metrics` for a re-judged run contains `rejudged from <RUN_ID>`.
- A re-judged run is an ordinary run for `metrics`, `diff`, `show`, `triage`, `label`, `agree` and
  `tasks health`.

### Correction after step 7 verification: one noise floor per judge

Found by the verifier on real runs: the noise floor was stored per set version only, so saving a
floor from runs graded by one judge replaced the floor of another judge, and a later comparison was
read against the wrong floor. This overrides the earlier noise-floor text where they differ.

- The key of an entry in `noise_floor.json` `entries` is `<set_version>` when the two runs have no
  judge, and `<set_version>:<judge identity>` when they have one. The entry itself is unchanged:
  `{value, run_a, run_b, time}`.
- `diff A B --save-noise-floor` writes under that key and replaces only an entry with the same key.
  `replaced` in its output is about that key only.
- `diff A B` reads the entry whose key matches B's set version and the judge identity the two runs
  share. With no matching entry, `noise_floor.value` is null and the verdict is `unknown`.
- When the two runs' judge identities differ (possible only with `--allow-judge-mismatch`),
  `noise_floor.value` is null and the verdict is `unknown`.
- An entry stored earlier under a bare set version therefore applies only to runs with no judge.
  Runs with a judge read `unknown` until a floor is saved for that judge.

## 12. Data upkeep: trace to task, blind labelling, stale labels (step 8)

Why: turning a real conversation into a task was manual; a person who sees the judge's verdict
before grading is pulled toward it; and a label given for one wording of a check was still counted
after the check was reworded. This section overrides earlier text where they differ.

### `tasks from-trace`

`tasks from-trace TRACE_FILE --list` prints one line per message of the trace: its index (from 0),
its role, the names of its tool calls, and the first 80 characters of its text. It needs no `--set`
and writes nothing. With `--json`: `{trace_id, scrubbed, messages: [{index, role, tool_calls: [name,
...], preview}]}`.

`tasks from-trace TRACE_FILE --cut N --id ID --checks FILE --reason TEXT [--tags A,B] [--split S]
[--context FILE] [--allow-unscrubbed]` adds one replay task built from the trace.

- `TRACE_FILE` is one trace file as written by `import`. A missing, malformed or wrong-schema file
  exits 2.
- The task's `conversation` is the trace's messages from index 0 to `N` inclusive, unchanged. The
  message at index `N` must have role `user`; otherwise, or when `N` is out of range, exit 2.
- `--checks FILE` is a JSON list of Check with at least one item. `--context FILE` is a JSON object
  stored as the task's `context`. `--tags` is a comma-separated list (default none). `--split`
  defaults to `tune`.
- The task gets `kind: replay`, `status: active` and `source_trace` set to the trace's `id`.
- A trace with `scrubbed: false` is refused with exit 2 unless `--allow-unscrubbed` is given.
- From there it behaves exactly as `tasks add`: same validation, same refusal of an existing or
  retired id, one changelog line with action `add`, same output.
- `--list` together with any of `--cut`, `--id`, `--checks` exits 2. Without `--list`, a missing
  `--cut`, `--id`, `--checks` or `--reason` exits 2.

### Blind labelling

`label-queue RUN_ID --out FILE [--n N] [--seed S]` writes a sheet of judge verdicts for a person to
grade without seeing them.

- Exit 2 when: the run does not exist; the current set version differs from the run's (the question
  text is read from the current task files); `--out` is missing or the file already exists; `N` is
  below 1.
- A candidate item is one `judge` check result (`pass` or `fail`) in one trial row of the run, for
  which no label with the same target and check id exists yet in `labels.jsonl`.
- With `--n N` (default 50) the sheet holds at most `N` items, chosen at random with `--seed`
  (default 0): up to `N // 2` whose verdict is `fail` and the rest `pass`; when one side has too
  few, the other side fills the remainder. With fewer than `N` candidates, all are taken. The same
  run, labels, `N` and seed give the same sheet. Items are in a seeded random order that does not
  follow the verdict.
- The sheet is `{schema, run_id, seed, items: [{target, check_id, question, scope, text, grade}]}`.
  `target` is `<run_id>/<task_id>/<trial>`. `question` and `scope` come from the check. `text` is
  the text the judge was given for that scope, built from the saved transcript. `grade` is null.
- The sheet never contains the judge's verdict, the judge's reason, the trial's grade or any other
  check's result. The command's own output gives the number of items written and nothing about how
  many were passes or fails; `--json` gives `{run_id, out, items}`.
- A run with no candidate item exits 0 and writes a sheet with an empty `items` list.

`label --from FILE --who NAME` records a filled sheet.

- Each item whose `grade` is `pass` or `fail` becomes one label. Items whose `grade` is null are
  skipped. Any other `grade` value, or a file that is not a sheet, exits 2 and writes nothing.
- It prints how many labels were written and how many items were skipped; `--json` gives
  `{written, skipped}`.
- `--from` together with the positional `TARGET CHECK_ID GRADE` exits 2.

### Stale labels

- A label gains `check_sha`: a string or null; a label line without the key reads as null.
- When a label is written (by `label` or `label --from`) for a trial target, and the set has an
  active or retired task with that task id holding a check with that check id, `check_sha` is the
  first 12 hex characters of the SHA-256 of the canonical JSON of that check as stored in the task
  file now. Otherwise it is null. Labels on `trace:` targets always have null.
- A label is **stale** when its `check_sha` is not null and differs from the `check_sha` computed
  the same way from the current task file, or when that task or check no longer exists. A label
  with a null `check_sha` is never stale.
- `agree` applies "latest line wins" first, then drops stale labels. Each check in its output gains
  `stale`: the number of labels dropped for that check. `labelled`, `agree` and the two error counts
  cover the remaining labels only. `labels` in `agree --json` counts the labels used, so it excludes
  stale ones. A check whose labels are all stale still appears, with `labelled: 0`.
- The text output of `agree` shows the stale count for every check that has one.

### Clarifications for step 8

- `tasks from-trace --list` works on an unscrubbed trace (exit 0) and reports `scrubbed: false`.
- `tasks from-trace` (build form) needs `--set` and prints what `tasks add` prints, text and
  `--json`. A `--context` file that is not a JSON object exits 2.
- The stored task's `conversation` is the trace's messages as the task format stores them (defaults
  filled in), in the same order with the same roles, text and tool calls.
- `label --from` needs `--who`; without it, exit 2.
- `label-queue` writes only the `--out` file, which may be anywhere. The sheet is written like every
  other JSON file (sorted keys, one trailing newline). Nothing in the set directory changes.
- In the text output of `agree`, the line of a check that has stale labels contains `stale N`.
- A task whose file is no longer in the set counts as "the task no longer exists".

### Corrections after the first cold trial (step 8)

Found when a fresh coding agent used the tool with only `AGENT.md`. They override earlier text.

**The noise floor is the interval half-width, not the size of the mean.** Two baseline runs with
the same total but four flipped tasks stored a floor of 0, because signed differences cancel.

- The stored `value` is the half-width of the 95% interval of the paired difference between the two
  runs: `t * sd / sqrt(m)` over the `m` shared tasks, with the same t table `diff` uses.
- The entry gains `method`, always `"t_half_width"`: `{value, method, run_a, run_b, time}`.
- `diff A B --save-noise-floor` exits 2 when the two runs share fewer than 2 tasks, since there is no
  interval. Nothing is stored.
- The verdict is `inside` when the absolute mean paired difference of the compared runs is less than
  or equal to the stored value, else `outside`.
- An entry without `method` was computed the old way and is ignored when reading: `noise_floor.value`
  is null and the verdict is `unknown`. Saving under its key replaces it (`replaced: true`).
- The text printed on saving contains `95% half-width`.

**Scrub placeholders in a task are flagged.** A user message that was only an email address became
`[email]`, and the agent under test could never identify the customer.

- `tasks add`, `tasks edit` and `tasks from-trace` write one line to standard error when any message
  text of the task's conversation contains `[email]`, `[phone]` or `[scrubbed]`. The line starts
  with `warning:`, names the task id and each placeholder found with its count. The exit code and
  standard output do not change.

**`run` shows progress.**

- `run`, `run --resume` and `rejudge` write one line to standard error for each trial they finish:
  `<task_id> trial <n>: <outcome>`, where the outcome is `pass`, `fail` or `error`. Trials skipped by
  `--resume` and error rows copied by `rejudge` get no line. Standard output is unchanged.
- A trial that `run --resume` or `rejudge` actually runs and that ends as an error gets a progress
  line with outcome `error`.
- `diff A B` without `--save-noise-floor` still exits 0 with fewer than 2 shared tasks, as before.

## 13. Dashboard, time split, check time limit, install script (step 9)

Why: the owner wants the tool reasonably usable by any coding agent, wants to see results on one
page, wants to see what takes the time, and will run the same trial with three coding agents and
compare them. A slow regular expression also hung `grade-traces` for over two minutes.

### 13.1 `dashboard`

`triana-evals dashboard --set DIR [--set DIR ...] --out FILE [--title TEXT] [--force] [--json]`

- Writes one self-contained HTML file. No network: no `http://` or `https://` URL anywhere in the
  file, no external script, stylesheet, font or image. Works when opened from disk.
- `--set` may be given more than once. Each value is `DIR` or `NAME=DIR`. The display name is
  `NAME`, or the directory's base name. Two sets with the same display name: exit 2.
- Refuses an existing `--out` file with exit 2 unless `--force`. A missing set directory: exit 2.
  A set with no runs is still shown, with an empty run list.
- The file holds the data once, as JSON, inside
  `<script type="application/json" id="triana-evals-data">`. The page is drawn from that element.
  `--json` prints the same object on stdout (the file is still written).
- Text output: `wrote dashboard for N set(s), M run(s) to FILE`.

Data object:

```
{"schema": "triana-evals/1", "title": TEXT, "generated_at": ISO_TIME,
 "sets": [{"name", "set_version", "tasks": {"tune": n, "held_out": n, "regression": n, "retired": n},
           "noise_floor": [{"key", "value", "method", "run_a", "run_b"}],
           "runs": [RUN...], "grid": {"task_ids": [...], "cells": {RUN_ID: {TASK_ID: CELL}}}}]}
```

`RUN`: `run_id`, `agent_label`, `status`, `k`, `set_version`, `judge_identity` (null when no judge),
`rejudged_from`, `started_at`, `ended_at`, `wall_seconds` (ended minus started, null when either is
missing), `graded`, `passed`, `errors`, `pass_rate` (null when `graded` is 0), `interval`
(`[low, high]` of the Wilson interval on trials, or null), `pass_at_k`, `pass_hat_k`,
`cost_usd_total`, `time` (13.2). Runs are ordered by `started_at`, oldest first.
Counts cover every split together.

`CELL`: `{"graded": n, "passed": n, "errors": n}` for one task in one run.

Held-out rule: `grid.task_ids` lists only tasks whose current split is `tune` or `regression`.
Held-out tasks never appear by id anywhere in the data object or the file; they are in the totals
only. Retired tasks are not in the grid.

Privacy rule: the data object and the file never hold conversation text, reply text, transcript
text, check reasons, judge reasons, check questions or socket commands.

Page content (drawn by inline script from the data; not tested beyond presence of each section id):
`id="summary"` one row per set with its latest complete run; `id="runs"` the run table with the
pass rate, its interval and the noise floor; `id="time"` where the time went; `id="grid"` task by
run cells. Light and dark themes follow the system setting.

### 13.2 Time split

- `TrialRow` gains `judge_latency_ms: float | null` (default null): the summed wall time of the
  judge socket calls made while grading that trial, null when no judge check ran. `rejudge` sets it
  for the new run. Old runs without the field read as null.
- `latency_ms` keeps its meaning: the agent socket call.
- `RUN.time` in the dashboard data:
  `{"agent_ms_total", "agent_ms_mean", "agent_ms_median", "agent_ms_max", "judge_ms_total",
    "judge_reported", "slowest": [{"task_id", "agent_ms_mean"}]}`.
  Totals are sums over trial rows that report the value; `judge_reported` is how many rows have a
  non-null `judge_latency_ms`; `slowest` holds at most 5 tasks, slowest first, held-out tasks
  left out. With no reported latency every number is null and `slowest` is empty.
- `metrics` text output gains one line per split with graded trials:
  `time: agent total S s, median S s, max S s; judge total S s (N of M trials reported)`.

### 13.3 Check time limit

- A `regex` check (and the pattern form of any other code check that takes a pattern) runs under a
  time limit. Default 5 seconds. `--check-timeout SECONDS` on `run`, `rejudge` and `grade-traces`
  changes it; a value that is not above 0 exits 2.
- On time-out the check result is `error` with reason `check_timeout`. It follows the existing rule
  for a check error: unknown, never pass or fail. The command carries on with the next check.
- The time-out must hold for a pattern that backtracks without end, for example
  `(a+)+$` on thirty `a` then `b`: the command returns within the limit plus a small margin.

### 13.4 Install script

- `install.sh` at the package root, executable, POSIX `sh`. It installs the CLI from the package
  directory it sits in: with `uv tool install` when `uv` is found, else `pipx install`, else
  `python3 -m pip install --user`. It stops with a clear message when Python is older than 3.11.
  It ends by printing how to check the install (`triana-evals --help`) and where the agent guide is.
- It never uses `sudo` and never downloads anything other than Python packages through the chosen
  installer.
- README gains an Install section with the one command.

### 13.5 Clarifications for step 9

- Time totals in `RUN.time` cover every split, held-out trials included. Only `slowest` leaves
  held-out tasks out. Retired tasks are also left out of `slowest`.
- With no reported latency, `judge_reported` is 0 and every other number in `time` is null.
- `cost_usd_total` is the sum over rows that report a cost, and 0 when none do.
- `noise_floor` lists every stored entry of the set, old method or new.
- `metrics` prints the time line once per split that has graded trials, and once for the overall
  block when it prints one. Seconds are printed with one decimal place.
- A check time-out in `run` and `rejudge` gives the existing error row for a check error; its detail
  names the check id and `check_timeout`.
- `--check-timeout` takes a decimal number above 0. `0`, a negative number, text and an empty value
  exit 2.
- A `NAME=` that equals another set's display name exits 2.

## 14. Dashboard with tabs, run comparison and filters (step 10)

Why: the owner found the one long page hard to use and asked for separate tabs and a page that can
be worked with, not only read. Section 13 stays in force unless this section says otherwise: one
self-contained file, no network, no conversation text, held-out tasks never named.

### 14.1 Page layout

Five tabs, shown one at a time. Tab buttons have ids `tab-overview`, `tab-runs`, `tab-compare`,
`tab-tasks`, `tab-time`. Panels have ids `overview`, `runs`, `compare`, `tasks`, `time`. The
section 13 ids `summary` and `grid` stay, inside `overview` and `tasks`. The open tab follows the
address hash (`#runs` and so on), so a tab can be linked and survives a reload. A set picker
(`id="set-picker"`) above the tabs chooses the set for every tab except Overview, which shows all
sets.

- Overview: one card per set (latest complete run: passed of graded, pass rate, interval, noise
  floor, errors) with a small pass-rate-by-run strip, then the section 13 summary table, then a
  warnings list.
- Runs: the run table of the chosen set, sortable by any column; choosing a run shows its per-check
  counts and its errors by reason.
- Compare: two run pickers (`id="run-a"`, `id="run-b"`); shows the call, the paired difference with
  its interval against the noise floor, the tasks that flipped each way, and per-check changes.
- Tasks: the task-by-run grid with a text filter, a filter by health flag and by tag, and a "failing
  in latest run" switch; choosing a task shows its cells across runs.
- Time: agent time against judge time per run, wall time, cost per run, slowest tasks.

### 14.2 Data added to the data object

Per set:

- `warnings`: list of `{"code", "run_id"}` (run_id null for a set-level warning). Codes:
  `no_noise_floor` (no stored entry with the current method for the latest complete run's set
  version and judge), `judge_unpinned` (a run with a judge check and no lock), `high_error_rate`
  (errors above 10% of graded plus errors), `run_incomplete`, `single_trial` (k is 1).
- `pairs`: one entry for every unordered pair of complete runs of the set, `run_a` the older:
  `{"run_a", "run_b", "comparable", "reason", "shared_tasks", "mean_diff", "interval",
    "noise_floor", "verdict", "call", "flips": {"pass_to_fail": [ids], "fail_to_pass": [ids]},
    "flip_counts": {"pass_to_fail": n, "fail_to_pass": n}}`.
  The numbers come from the same code as `diff A B` (B minus A). `comparable` is false, with
  `reason` `judge_differs` or `no_shared_tasks`, exactly when `diff` would refuse or has nothing to
  compare; then every number is null, lists are empty and `call` is `unknown`. `verdict` is the
  `diff` noise-floor verdict (`inside`, `outside`, `unknown`). `flips` lists hold only tasks that
  are not held out; `flip_counts` count every flipped task.
- `call`: `better` when `mean_diff` is above 0, `verdict` is `outside` and the interval does not
  include 0; `worse` for the mirror case; `cannot_tell` when a noise floor exists and neither holds;
  `unknown` when there is no usable noise floor or the pair is not comparable.
- `grid.health`: `{TASK_ID: [flags]}` from the same code as `tasks health`, and `grid.tags`:
  `{TASK_ID: [tags]}`, both only for tasks in `grid.task_ids`.

Per run:

- `checks`: `[{"check_id", "kind", "passed", "failed", "errors"}]`, counted over trials of tasks
  that are not held out, ordered by `check_id`.
- `error_reasons`: `{REASON_CODE: n}` over the run's error rows (the reason code only, never the
  detail text).

The privacy rule of 13.1 covers the new fields: no check question, no reason text, no error detail.

### 14.3 Clarifications for step 10

- A complete run has `status` `complete`. Other runs are left out of `pairs` and of "latest complete
  run".
- For a pair that is not comparable every number is null, `shared_tasks` included.
- `no_noise_floor` is a set-level warning (`run_id` null). A stored value of 0 counts as present. An
  entry without `method` does not count. The other warning codes name the run.
- `judge_unpinned` names a run whose judge socket is set and has no lock, whether or not a task has
  a judge check.
- `high_error_rate` needs errors strictly above 10% of graded plus errors.
- `checks` groups by `check_id` across tasks and lists only checks that ran. `error_reasons` counts
  every error row of the run, held-out tasks included.

## 15. Agent-first dashboard, baseline run and eval wording (step 11)

Why: the owner opened the tabbed page and could not read it. It is organised around the tool's own
words and shows every set at once. A person who opens it for the first time has one question: "I
changed my agent; did the change help?" The page now starts from the agent and answers that
question first. The owner's eval notes use the words evaluation suite, eval run, trial and grader;
the page uses those words. Sections 13 and 14 stay in force unless this section says otherwise.

### 15.1 Agents

- A `dashboard --set` value is `DIR`, `NAME=DIR` or `AGENT/NAME=DIR`. The part before the first `=`
  is split at its first `/`: the left side is the agent name, the right side the display name. Both
  are stripped of surrounding spaces. An empty agent name or an empty display name: exit 2.
- With no agent part, the agent name is the display name (one agent holding one suite).
- Display names must still be unique across the whole command (exit 2 otherwise).
- Every set in the data object gains `"agent": NAME`. The data object gains
  `"agents": [{"name", "sets": [display names]}]`, agents in first-seen order, sets in command order.

### 15.2 Baseline run

`triana-evals baseline --set DIR [RUN_ID] [--clear] [--json]`

- With `RUN_ID`: marks that run as the set's baseline. The run must exist and have status
  `complete`, otherwise exit 2. Writes `baseline.json` in the set directory:
  `{"schema": "triana-evals/1", "run_id": ID, "marked_at": ISO_TIME}`. Replaces an earlier mark.
  Text output: `baseline: ID`.
- With `--clear`: removes the mark (no error when there is none). Text: `baseline: none`.
  `RUN_ID` together with `--clear`: exit 2.
- With neither: prints the current mark, `baseline: ID` or `baseline: none`.
- `--json` prints `{"schema", "run_id": ID or null, "marked_at": TIME or null}`.

### 15.3 Data added to the data object

Per set:

- `baseline_run_id`: the marked run id, or null when there is no mark or the marked run is no longer
  a complete run of the set.
- `default_pair`: `{"run_a", "run_b"}` or null. `run_b` is the latest complete run. `run_a` is the
  baseline run when there is one and it is not `run_b`; otherwise the complete run just before
  `run_b`. Null when the set has fewer than two complete runs, and null when the baseline run is the
  latest complete run (nothing has been run since the baseline).
- `health_counts`: `{"always_pass": n, "always_fail": n, "half_pass": n, "never_run": n}`, counted
  over every active task, held-out tasks included, from the same code as `tasks health`.
- `agreement`: null when the set has no labels for the latest complete run; otherwise
  `{"run_id", "labelled": n, "agree": n, "stale": n}` summed over checks, from the same code as
  `agree --run` (stale labels are not in `labelled` or `agree`).

Per run:

- `held_out_graded`: number of graded trials of tasks whose current split is `held_out`.

The privacy rule and the held-out rule cover the new fields.

### 15.4 Page layout

One page, top to bottom. An agent picker (`id="agent-picker"`) at the top left chooses the agent;
every section below shows that agent only. When the agent has more than one suite, the suite picker
(`id="set-picker"`) sits beside it. The chosen agent and suite follow the address hash and survive a
reload.

1. `id="verdict"`: "Did the change help?" for the suite's `default_pair`: the call in words (Better,
   Worse, Cannot tell, Not enough data), one sentence giving the difference, its interval and the
   noise floor, and the two runs with their labels and dates. With no `default_pair` it says what is
   missing (no eval run yet, one eval run only, nothing run since the baseline).
2. `id="changes"`: tasks that went from pass to fail and from fail to pass, then the change by tag
   and by grader. Held-out tasks are counted, never named.
3. `id="trust"`: "Can you trust this number?": tasks in the suite by part, `health_counts`, whether
   the held-out part was run (`held_out_graded` of `run_b`), `agreement`, trials with no verdict,
   and the section 14 warnings in plain sentences.
4. `id="details"`: closed by default. Holds the section 14 tabs (Runs, Compare, Tasks, Time) with
   their ids unchanged. The Overview tab and its `overview` panel are removed; `id="summary"` moves
   inside `details`.
5. `id="setup"`: shown in place of 1 to 3 when the chosen suite has no complete run: the short list
   of steps to a first eval run (add tasks, run, run again for the noise floor, mark a baseline).

### 15.5 Wording

The page text and the `--help` text use the eval notes' words. Command names, option names, file
names and JSON keys do not change.

| Tool word | Page and help word |
| --- | --- |
| set | evaluation suite (suite) |
| set version | suite version |
| run | eval run |
| check | grader |
| judge check | model judge |
| error row | trial with no verdict |
| tune split | everyday part |
| held_out split | held-out part |
| regression split | regression eval |

The visible page text never uses the words "set version", "check" or "split" for these things. The
data object keeps its keys.

### 15.6 Clarifications for step 11

- `health_counts` has exactly the four `tasks health` flags as keys. (The first draft said `stale`;
  that flag does not exist.)
- `baseline --clear` deletes `baseline.json`.
- `id="details"` is a `<details>` element without the `open` attribute. The page order is pickers,
  `verdict`, `changes`, `trust`, `details`; `summary` and the tabs are inside `details`. Each new id
  appears once.
- `a/b/c=DIR`: agent `a`, display name `b/c`. `=DIR`, `/N=DIR`, `a/=DIR` (after stripping): exit 2,
  and `--out` is not written.
- A mark that names a deleted run or a run that is not complete gives `baseline_run_id` null and the
  fallback `default_pair`.
- `held_out_graded` is counted for every run, complete or not.
- The words "suite", "eval run" and "grader" appear in the static page text, not only in text drawn
  by script.

## 16. The dashboard as a local app: live data, levels, history, coverage (step 12)

Why: the owner read the step 11 page and said it has too much text and too little emphasis on the
numbers, that it should feel like a dashboard that is reused, not a page that is written once, and
that it should be an app. The owner also asked where the comparison lives, what happens with more
than five eval runs, what happens when a model judge is added, and for an eval coverage number.
Sections 13 to 15 stay in force unless this section says otherwise.

### 16.1 Workspace file

`--config FILE` on `dashboard` and `app` names a JSON file so the same view is opened again without
retyping:

`{"schema": "triana-evals/1", "title": TEXT (optional),
  "agents": [{"name": TEXT, "suites": [{"name": TEXT, "dir": PATH}]}]}`

- A relative `dir` is resolved against the folder holding the file.
- The rules of 15.1 apply (non-empty names, unique suite names, a missing directory is exit 2).
  A file that is missing, is not JSON or does not have this shape: exit 2.
- `--config` and `--set` may be given together; the `--set` suites come after the file's.
  Neither given: exit 2. `--title` overrides the file's title.

### 16.2 `app`

`triana-evals app (--config FILE | --set ... ) [--port N] [--no-open] [--title TEXT]`

- Starts a local web server from the standard library only, bound to `127.0.0.1` and nothing else.
  Default port 8765; `--port 0` lets the system choose. A port in use: exit 2.
- Prints `triana-evals app: http://127.0.0.1:PORT/` on stdout (flushed), then opens that address in
  the default browser unless `--no-open`. Runs until interrupted; an interrupt exits 0.
- Routes, all read-only, `GET` only (any other method: 405):
  - `/` the app page (the same file `dashboard` writes, without embedded data).
  - `/api/data` the data object as JSON, built from the directories at the time of the request, so
    a new eval run shows after a refresh with no rebuild. `Cache-Control: no-store`.
  - anything else: 404.
- The server never writes to a suite directory. Bad arguments (16.1) fail before the server starts.

`dashboard` keeps writing one self-contained file. It is the same app with the data embedded (a
snapshot). The page reads the embedded data when present, otherwise it fetches `/api/data`. The file
still holds no `http://` or `https://` URL; the fetch uses a relative address.

### 16.3 Coverage

An optional `coverage.json` in a suite directory declares what the suite is meant to cover:

`{"schema": "triana-evals/1", "categories": [{"name": TEXT, "tags": [TAG, ...]}]}`

A category is covered when at least one active task carries one of its tags. Per suite the data
object gains `coverage`: null when the file is absent, otherwise
`{"covered": n, "total": n, "categories": [{"name", "tasks": n}]}` in file order, `tasks` counting
active tasks of every part. A file that is not valid: exit 2 for `dashboard`, and for `app` at
start. Category names and tags are shown on the page; they are the owner's words, not conversation
text.

### 16.4 Page: an app shell, numbers first

The page is laid out by the levels of an eval: eval run, task, grader. Numbers lead; each number has
a label of a few words; there are no explaining paragraphs. Help text sits behind a small "?" on
the tile it explains.

Fixed frame, the same for every agent:

- Side bar: agent picker (`id="agent-picker"`), suite picker (`id="set-picker"`), and the views:
  `nav-overview`, `nav-history`, `nav-tasks`, `nav-graders`, `nav-runs`. Panels have ids `overview`,
  `history`, `tasks`, `graders`, `runs`. One panel shows at a time; the address hash holds agent,
  suite, view and the compared pair.
- Top strip (`id="eval-identity"`): what eval this is: suite and suite version, number of tasks by
  part, kind (`capability eval` when the latest complete eval run's pass rate is below 0.9,
  otherwise `regression eval`), graders (count of code graders and of model judges), trials per
  task, and the judge identity when there is one.
- Pair picker in the top strip (`id="run-a"` before, `id="run-b"` after). It starts on the suite's
  `default_pair`. It is the only place a comparison is chosen; every view shows before, after and
  change for that pair. In the app a refresh control (`id="refresh"`) fetches the data again.

Views:

- Overview. `id="verdict"`: tiles for pass rate now (with passed of graded), change against before,
  noise floor, and the call. `id="changes"`: tiles for tasks broken and fixed, trials with no
  verdict, pass^k. `id="trust"`: tiles for tasks that can show a change (active tasks that neither
  always pass nor always fail, of active tasks), held-out tasks, grader agreement with human labels,
  eval run coverage (graded of planned trials) and category coverage (16.3, "not declared" when
  null). Section 14 warnings show as a mark on the tile they concern. `id="setup"` replaces these
  when the suite has no complete eval run.
- History (`id="history"`): one small chart per metric with eval runs in time order: pass rate with
  its interval and the noise band, pass^k, trials with no verdict, cost, agent time and judge time;
  then one line per grader. The baseline is marked. A change of suite version or of judge identity
  between neighbouring eval runs breaks the line and is labelled. Choosing two points sets the pair.
  Charts are inline SVG drawn by the page's own script.
- Tasks: the task by eval run grid (`id="grid"`) with the section 14 filters, plus before and after
  for the pair on each row and the lists of broken and fixed tasks.
- Graders: one row per grader: kind (code grader or model judge), before, after, change; then the
  change by tag. Model judges are listed apart from code graders, with the judge identity,
  whether it is pinned, and agreement with human labels.
- Runs: the eval run table (`id="summary"`), per-run graders and reasons for trials with no verdict,
  and time and cost (`id="time"`). A re-judged eval run is marked as "judge changed", not as an
  agent change.

Removed from step 11: the `details` element, the `compare` panel and the ids `tab-runs`,
`tab-compare`, `tab-tasks`, `tab-time`.

Kept: 15.5 wording, the privacy rule, the held-out rule, no network, light and dark themes.

Look: one considered design, not a default template: an instrument-panel feel, dense, with tabular
numerals for every number. No web fonts (no network), so type comes from fonts already on the
machine, chosen with a fallback stack.

### 16.5 Clarifications for step 12

- "Active tasks of every part" includes held-out tasks: they count towards a category. Their ids
  still never appear.
- The served `/` page has no `triana-evals-data` element, or an empty one, and names `api/data`.
- A workspace file without `title` uses the default title. A wrong `schema` value in a workspace or
  coverage file: exit 2.
- A suite name used both in the file and by `--set`: exit 2.
- An empty `categories` list gives `covered` 0 and `total` 0.
- `PUT`, `DELETE` and `PATCH` also give 405.

## 17. Trial drill-down and the judge record (step 13)

Why: the owner asked to open one eval run and see its details: the task data, the transcript of a
trial, and what each grader or model judge decided and why. Until now the app showed counts only.
Sections 13 to 16 stay in force unless this section says otherwise.

### 17.1 Privacy rule, amended

- `/api/data` and the `dashboard` snapshot are unchanged: no conversation text, no grader reasons,
  no socket commands, no held-out task ids.
- Conversation text and reasons are served only by the two new `app` routes below, on request, for
  one eval run or one trial at a time. The snapshot never holds them.
- Held-out tasks stay locked on both routes: counts only, no ids, no text.
- Every `app` route answers 403 `{"error": "bad host"}` unless the request's `Host` header is
  `127.0.0.1:PORT` or `localhost:PORT` for the port being served. This check comes first.
- Socket commands are never served. A judge is described by its identity and stored lock only.

### 17.2 The judge record

The judge socket response gains one optional field, `raw` (string): the model's reply as the socket
received it. A `raw` that is present and not a string is `socket_bad_shape`.

A run directory gains `judge.jsonl`, one line per judge call that returned a response, in the order
graded:

`{"schema", "run_id", "task_id", "trial", "check_id", "question", "scope", "grade", "reason",
  "raw"}`

`raw` is null when the socket gave none. A judge call that failed writes no line. `run` and
`rejudge` both write the file; it is absent when no judge call returned a response. Trial rows,
error rows and transcripts are unchanged.

### 17.3 `GET /api/run?suite=NAME&run=RUN_ID`

`suite` is the suite name as shown in `/api/data`. Reply 200:

`{"suite", "run_id", "status", "agent_label", "note", "k", "set_version", "git_commit",
  "started_at", "ended_at", "rejudged_from",
  "judge": null | {"identity", "lock": null | {...the stored lock...}},
  "tasks": [{"task_id", "split", "tags", "trials": [
      {"trial", "grade", "failed_checks": [ID, ...], "cost_usd", "latency_ms", "turns",
       "error_reason"}]}],
  "held_out": {"tasks": n, "trials": n, "passed": n, "failed": n, "no_verdict": n}}`

- `tasks` lists the run's tasks that are not held-out, in the run's task order. `trials` holds one
  entry per planned trial `0..k-1`.
- `grade` is `"pass"`, `"fail"` or `"no_verdict"`. A trial with an error row, or with neither a
  trial row nor an error row, is `"no_verdict"`; then `failed_checks` is `[]`, the three numbers are
  null and `error_reason` is the error row's reason (null when there is no row).
- For a graded trial `failed_checks` lists the ids of checks whose result is `fail`, in order, and
  `error_reason` is null.
- A task of the run that is no longer in the suite is listed with `split` null and `tags` `[]`.
- `held_out` counts the run's held-out tasks and their planned trials.
- A run of any status may be asked for.

### 17.4 `GET /api/trial?suite=NAME&run=RUN_ID&task=TASK_ID&trial=N`

Reply 200:

`{"suite", "run_id", "task_id", "trial", "grade", "cost_usd", "latency_ms", "turns",
  "task": null | {...the task file as stored...},
  "transcript": null | {...the transcript file as stored...},
  "checks": [{"id", "kind", "result", "reason",
              "judge": null | {"question", "scope", "raw"}}],
  "error": null | {"reason", "detail"}}`

- `grade` and the three numbers follow 17.3.
- `task` is null when the task is no longer in the suite. `transcript` is null when no file was
  saved for the trial.
- `checks` comes from the trial row, in order; `[]` for a trial with no verdict. `kind` is the
  check's type in the task (`contains`, `judge`, ...), null when the task or the check is gone.
  `judge` is the matching `judge.jsonl` line for that check, null for a check that is not a judge
  check or for a run that has no line for it.
- `error` is the error row for the trial, else null.

### 17.5 Errors on both routes

- A missing or repeated parameter, or `trial` that is not a whole number `>= 0`: 400.
- Unknown suite, unknown run, a task that is not in the run, or `trial >= k`: 404.
- A held-out task on `/api/trial`: 403 `{"error": "held-out task"}`.
- `run` and `task` are matched against the names found on disk. They are never joined into a path
  as given, so `..`, `/` and absolute paths only ever give 404.
- Both replies carry `Cache-Control: no-store`. Other methods: 405 as before.

### 17.6 Page

In the Runs view:

- Choosing a row of the eval run table shows `id="run-detail"` for that eval run: its settings
  (agent label, note, trials per task, suite version, start and end, judge identity and the lock's
  model when pinned, "judge changed" when re-judged) and a task table `id="run-tasks"`: one row per
  task with verdict, trials passed of k, the graders that failed, time and cost. Numbers lead.
  A filter `id="run-tasks-filter"` offers all, failed, no verdict, and one entry per grader that
  failed at least once. Held-out tasks show as one summary line with counts.
- Choosing a task row shows `id="trial-detail"` with three parts: `id="trial-task"` (the task: its
  context, opening messages, tags and graders), `id="trial-transcript"` (the conversation turn by
  turn, tool calls and end state when present), `id="trial-graders"` (one row per grader: kind,
  pass or fail, reason; for a model judge also the question and, when stored, the raw reply). A
  trial with no verdict shows its error reason and detail instead of grader rows. With k > 1 a
  trial picker `id="trial-picker"` switches trials.
- When the pair picker's other eval run holds the same task, `id="trial-other"` shows that run's
  verdict and failed graders for it, with a control that opens that trial.
- The address hash also holds `run`, `task` and `trial`, so a trial can be reopened.
- All fetched text is put on the page as text, never as markup.
- In a snapshot (embedded data) the drill-down is replaced by `id="drill-unavailable"`, which says
  that trials are shown by `triana-evals app`. The snapshot makes no request for a run or a trial.

Out of scope: labelling, re-running or re-judging from the app, search across transcripts.

### 17.7 Clarifications for step 13

- "No longer in the suite" means the task file is absent from `tasks/`. A retired task is still in
  the suite: it is listed with its stored `split` and `tags`, and `task` and `kind` are served.
- A task is held-out by its current split in the suite. A task whose file is gone cannot be known
  as held-out, so it is listed.
- Order of checks on both routes: `Host` (403), then parameters (400), then unknown names (404),
  then the held-out refusal (403).
- `run`, `task` and `suite` are compared to the names on disk exactly (case included).
- `judge.jsonl` is written like the other `.jsonl` files (compact JSON per line); the order of
  keys inside a line is not specified. The order of lines is the order the calls returned: the
  run's task order for `run`, sorted task id order for `rejudge`.
- A page id is the literal text `id="NAME"` in the page file, once.

## 18. Eval runs as a list, a run page and a task side panel (step 14)

Why: the owner found the Runs view confusing with three levels stacked on one page (every eval
run, one run's tasks, one trial). The owner chose a layout from wireframes: the base screen is only
the list; choosing an eval run opens that run on its own page; choosing a task opens a side panel
with its trials; choosing a trial shows it in that panel, with a way back at each level.
Page only: no command, route or data change. Section 17 stays in force unless this section says
otherwise.

### 18.1 Base screen

The `runs` panel holds only the eval run table (`id="summary"`), full width. Nothing opens below
it. Each row is a control that opens the run page of that eval run.

### 18.2 Run page

`id="run-page"`, shown in place of the `runs` panel while an eval run is open. The side bar and the
top strip stay. From top to bottom:

- `id="run-back"`: returns to the base screen. Beside it the eval run id and its settings
  (`id="run-detail"`, the settings of 17.6).
- `id="run-metrics"`: one strip of tiles, numbers first: pass rate (with passed of graded), change
  against the pair's other eval run with the call, trials with no verdict, pass^k, and then, inside
  `id="time"`, cost, agent time, judge time and the slowest task's time. The per-run bars and the
  slowest-tasks list of earlier steps are removed.
- `id="run-tasks-filter"` and `id="run-tasks"` (17.6), full width.
- `id="run-graders"`: the per-grader table of this eval run, folded shut until opened.

### 18.3 Task side panel

`id="task-panel"`: opens at the right of the run page, about one third of its width, when a task
row is chosen; the task table keeps the rest. `id="task-panel-close"` closes it. It holds
`id="trial-detail"`, which has two states:

- Trial list (the state on opening): the task id, trials passed of k, mean time, then
  `id="trial-picker"`: one entry per planned trial with its verdict and the number of graders that
  failed, each a control that opens that trial; then `id="trial-other"` (17.6). The list shows for
  k = 1 too. No conversation text is fetched in this state.
- Trial open: `id="trial-back"` returns to the trial list. Then `id="trial-graders"`,
  `id="trial-transcript"` and `id="trial-task"`, in that order, the task folded shut until opened.
  `/api/trial` is fetched only on entering this state.

Below a panel width that fits both, the side panel covers the task table instead of squeezing it.

### 18.4 Address and going back

- The hash holds `run` only while a run page is open, `task` only while the side panel is open and
  `trial` only while a trial is open. A hash with `task` and no `trial` opens the trial list.
- Opening a run, a task or a trial adds a history entry, so the browser's back button steps back
  one level, as `run-back`, `task-panel-close` and `trial-back` do. The Escape key steps back one
  level too.
- Opening the Runs view with no `run` shows the base screen; no eval run is opened by default.
- In a snapshot, opening an eval run shows the run page with its metrics and
  `id="drill-unavailable"` in place of the task table and side panel.

### 18.5 Kept

Every id of 17.6 is still present exactly once, as are `summary` and `time`. All fetched text is
put on the page as text. Wording (15.5), no network, light and dark themes, the held-out rule.

### 18.6 Clarifications for step 14

- Every id named in 18.2, 18.3 and 18.5 is static markup in the page file: written as the literal
  attribute `id="NAME"` in the HTML, exactly once, outside any script. The script may fill them,
  show them or hide them, but does not create them. The nesting in 18.2 and 18.3 holds in that
  markup: `run-page` holds `run-back`, `run-detail`, `run-metrics` (which holds `time`),
  `run-tasks-filter`, `run-tasks`, `run-graders` and `task-panel`; `task-panel` holds
  `task-panel-close` and `trial-detail`; `trial-detail` holds `trial-picker`, `trial-other`,
  `trial-back`, `trial-graders`, `trial-transcript` and `trial-task`, with the last three in that
  order. `summary` is in the `runs` panel and `run-page` is not.
- Parts inside those elements (rows, tiles, picker entries) may be built by script.
- The history and key behaviour of 18.4 is tested only as far as a static file allows: the script
  calls `pushState`, listens for `popstate` and for the `Escape` key, and names `run`, `task` and
  `trial` as hash keys.


## 19. Triana mark, brand fonts and one icon set (step 15)

Why: the owner approved the step 14 layout and asked for the trytriana.com logo and fonts, and for
type and icons that do not look like a default template. Page only. Colours, layout and every
earlier section stay as they are.

### 19.1 Mark

The side bar's brand block shows the Triana mark followed by the wordmark `Triana` and, smaller,
`Evals`. The mark is the site's own vector (`triana-lazo-favicon-master.svg` of the Triana app),
inlined once as an `<svg id="brand-mark">` that takes the text colour (`currentColor`), so it works
in light and dark. The same mark is the page icon, as a `data:` URI in a `<link rel="icon">`.

### 19.2 Fonts

The site's three families, embedded in the page as `@font-face` rules with `data:` URIs (WOFF2,
Latin subset), so the page still makes no network request and a snapshot still carries its look:

- `Manrope` (display): the wordmark, view titles, eval run and suite names in headings.
- `Hanken Grotesk` (body): labels, table text, controls, the conversation.
- `JetBrains Mono` (mono): ids, suite versions, verdict labels and every number, with tabular
  figures.

Each family keeps a fallback stack of fonts already on the machine. No other family is named as a
first choice. The page file stays under 1 MB.

### 19.3 Icons

Every icon on the page comes from one published set, Phosphor Icons (regular weight, MIT licence),
inlined as `<svg>` with `fill="currentColor"` and a `256 256` view box. No icon is hand-drawn, no
emoji or text glyph stands in for an icon (arrows such as `←`, `›`, `▸` and `✕` become icons), and
no second set is mixed in. An icon that carries meaning alone has an accessible name; one beside
its label is hidden from assistive technology.

### 19.4 Licences

`THIRD_PARTY_NOTICES.md` at the package root names Manrope, Hanken Grotesk and JetBrains Mono (SIL
Open Font Licence 1.1, with the licence text) and Phosphor Icons (MIT, with the licence text), and
the source of each. The font files used for embedding are kept under
`src/triana_evals/assets/fonts/` with a short script or note saying how the page's `data:` URIs
were made from them.

### 19.5 Kept

The rules of earlier sections: no `http://` or `https://` in the page file, no network, text put
on the page as text, every id exactly once, wording, light and dark themes.

### 19.7 Palette (added: the owner asked for the brand palette too)

This replaces "Colours ... stay as they are" in the opening of section 19. The page's colour tokens
take the Triana brand tokens (`triana-brand-tokens.css` of the Triana app), by value:

- Light theme. Canvas `#f2f4e9` with the brand's dot grid (1px dots, `rgba(164, 167, 147, 0.6)`,
  26px spacing); cards `#fdfdfb`; secondary surface `#f6f7f0`; text `#0b0c08`, `#3a3b37`,
  `#686965`, `#92938f`; hairlines `#e1e2dc`, `#cfd0c9`, `#b7b8b0`.
- Accent: acid green `#d7f144` (strong `#c3de00`), used only as a small signal for the one active
  thing (the current view in the side bar, the chosen row's edge marker, the live dot), never as a
  large fill and never as text on a light surface; green-tinted text on light is `#354b00`.
- State colours, state only: pass `#008039` on `#cbf4d5`, fail `#c90f1a` on `#ffdfd9`, warning and
  mixed `#a66d00` on `#ffecc9`. No verdict stays neutral ink on a hairline.
- Dark theme: built from the brand's dark surface `#080a05` with text `#cdcec9`, the same accent,
  and state colours lightened only as far as needed to read on the dark surface.
- No blue or indigo anywhere on the page. No gradients other than the dot grid, no glow, no glass.
  The only shadow is the brand's card shadow. Radii: 4px small, 8px cards, pills for chips and
  buttons that are pills today.
- Text keeps a contrast of at least 4.5 to 1 against its surface in both themes.

### 19.6 Clarifications for step 15

- The page icon is a `<link rel="icon">` with a `data:image/svg+xml` href. The file may not hold
  the text `http://` (19.5), but an SVG image needs its `xmlns` to render, so the data URI must be
  base64 or percent-encoded in a way that does not write the namespace URL out in the page file.
  The test decodes the URI and requires `xmlns="http://www.w3.org/2000/svg"` in the decoded SVG.
- Earlier tests forbade any `<link>` in the page. They now forbid every `<link>` except
  `rel="icon"`.
- Static icons: every `<svg>` in the markup other than `brand-mark` has `viewBox="0 0 256 256"`
  and `fill="currentColor"`, and is either `aria-hidden="true"` or has an accessible name
  (`aria-label` or `role="img"`).
- Icons built by script: a view box written in the script as a complete literal of four numbers
  (`viewBox: "0 0 256 256"`, `setAttribute("viewBox", ...)`, `viewBox="..."` inside a string) must
  be `0 0 256 256`. A view box assembled at run time from numbers (the charts, for example
  `"0 0 " + W + " " + H`) is not a complete literal and is not checked.
- Glyphs: the banned glyphs are looked for in the visible text (character references decoded), in
  the script after `\uXXXX` escapes are decoded (comments included), in the CSS (including CSS
  escapes such as `\2192`) and in attribute values. Dashes, the minus sign, the middle dot and the
  plus-minus sign are not banned.
- Fonts: each `@font-face` has a WOFF2 `data:` URI. Every font-family declaration, every
  `--font-*` custom property and every `font` shorthand, with `var()` resolved, has a brand family
  first and at least one more family after it. Each embedded font equals a `.woff2` file under
  `assets/fonts/` whose name contains its family name (spaces ignored, any case).
- Palette (19.7): each listed colour value appears in the CSS (case-insensitive). Blue or
  indigo, scanned over every colour literal in the CSS and the script with `data:` payloads left
  out: hex and `rgb()` or `rgba()` are blue when the blue channel exceeds both red and green by
  more than 24; `hsl()` when the hue is 200 to 290 degrees with saturation of 20% or more;
  `oklch()` when the hue is 200 to 290 with chroma of 0.04 or more. The only gradient is the radial
  dot grid (26px, the brand dot colour). No `backdrop-filter`, `text-shadow`, `drop-shadow` or
  `blur(`.
- Contrast (19.7) is checked on the fixed brand values, as a guard on the spec: the three ink
  colours on the three light surfaces, pass, fail and warning on their soft backgrounds, and dark
  text on the dark surface, each at least 4.5 to 1. Measured: pass on its soft background is 4.21
  and warning on its soft background is 3.76, so two pairs fail until the spec chooses other
  values or limits the rule. `#92938f` (about 3 to 1) is not in the checked pairs.
- State text, made exact: the brand's pass and warning colours on their own soft backgrounds
  measure 4.21 and 3.76 to 1, below the rule. So the brand values `#008039` and `#a66d00` stay for
  dots, squares, borders and chart marks, and text uses one darker step of the same hue: pass text
  `#006b30` (5.54 on `#cbf4d5`), warning text `#855700` (5.38 on `#ffecc9`); fail text stays
  `#c90f1a` (4.71 on `#ffdfd9`). The 4.5 rule for state text is tested on these three text values,
  not on `#008039` and `#a66d00`.
- Faint ink (19.7): `#92938f`, written as hex or as `rgb(146, 147, 143)`, directly or through a
  custom property (following `var()` chains), is never the value of a `color` declaration in the
  CSS, an inline style, or a `color` style written in the script. Other properties (`border-color`,
  `background`, `stroke`, `fill`, `outline`) may use it. SVG `fill` and `stroke` attributes are not
  `color` properties.
- Contrast and state text: the pairs are checked on the text values of "State text, made exact"
  (19.7): pass `#006b30` on `#cbf4d5`, fail `#c90f1a` on `#ffdfd9`, warning `#855700` on
  `#ffecc9`, each at least 4.5 to 1 (5.54, 4.71 and 5.38). The dot and border values `#008039` and
  `#a66d00`, and the text values `#006b30` and `#855700`, must each appear in the CSS.

## 20. Release fixes: scrubbed runs, held-out ids, default pair, health scope, judge cost, the call (step 16)

Why: a second blind trial (a fresh coding agent with only `AGENT.md`) judged three planted releases
correctly, and its friction log showed places where the tool breaks its own promises or misleads.
The owner asked for all of them fixed before a first release. Earlier sections stay in force unless
this section says otherwise.

### 20.1 Saved runs are scrubbed

`import` scrubs traces, but a replayed agent's own reply, tool calls and tool results were saved
as they came. From this step `run` and `run --resume` scrub what they save:

- Graders and the model judge still see the unscrubbed evidence. Scrubbing happens after grading,
  just before writing.
- The section 8 scrub (emails, phone numbers) is applied to every string of the saved transcript
  (reply, tool call arguments and results, end state), to every grader `reason` in the trial row,
  to `reason`, `raw` and `question` in `judge.jsonl`, and to `detail` in error rows.
- `--scrub-field NAME` (repeatable) on `run` also replaces the value of every key `NAME` in saved
  tool calls and end state with `[scrubbed]`, as in section 8.
- `--no-scrub` on `run` saves everything as it came. The manifest gains `scrubbed`: `true`, or
  `false` with `--no-scrub`. `run --resume` keeps the run's setting and refuses a different one.
  Manifests written before this step have no `scrubbed` key and read as not scrubbed.
- `rejudge` grades from the saved transcript, so on a scrubbed run the judge sees placeholders. The
  new run copies the source run's `scrubbed` value. `rejudge` prints one `warning:` line when the
  source run is scrubbed and any saved reply holds a placeholder.
- `/api/data` gains per eval run `scrubbed` (true, false). The run page marks an eval run that is
  not scrubbed with the words `not scrubbed`.

### 20.2 Held-out task ids are withheld everywhere results are read

A task is held-out by its current part. Unless `--include-held-out` is given:

- `diff`: the pass-to-fail and fail-to-pass lists leave out held-out tasks. Text and JSON gain
  `withheld`: `{"pass_to_fail": n, "fail_to_pass": n}`. The paired difference still uses all tasks.
- `tasks health`: flags of held-out tasks are counted in the totals but their ids are not listed;
  text and JSON gain `withheld` with the count per flag.
- `metrics`: per-task rows of held-out tasks are left out; the per-part totals stay; `withheld`
  gives the number of rows left out.
- `tasks split`, `tasks list` and `tasks graduate` manage the suite and still print ids.

### 20.3 Default pair

`rejudged_from` runs are never chosen as before or after. With `candidates` = the complete eval
runs that are not re-judged copies, oldest first:

- A baseline is marked and it is a candidate: `run_a` is the baseline. `run_b` is the latest
  candidate that started after the baseline and whose agent identity or agent label differs from
  the baseline's; when there is none, the latest candidate that is not the baseline; when there is
  none, no default pair.
- No baseline: `run_b` is the latest candidate. `run_a` is the latest earlier candidate whose agent
  identity or agent label differs from `run_b`'s; when there is none, the candidate just before
  `run_b`; with fewer than two candidates, no default pair.

### 20.4 Health scope

`tasks health`, and the health counts of `/api/data`, leave out re-judged copies. `tasks health`
gains `--label LABEL` (repeatable) to count only eval runs with that agent label, prints
`counted N eval run(s): ID, ...` and gives `runs_counted` in JSON.

### 20.5 Judge cost

- The judge socket response gains optional `cost_usd` (a number; any other type is
  `socket_bad_shape`). `judge.jsonl` lines gain `cost_usd` (null when absent).
- Trial rows gain `judge_cost_usd`: the sum over the trial's judge calls that reported a cost, null
  when none did. Rows written before this step read as null.
- `metrics` and `/api/data` give per eval run `judge_cost_usd` (the sum, null when no trial has
  one) beside the existing agent cost, and `judge_cost_reported` (trials with a judge cost of
  trials that made a judge call).
- Run page: the cost tile shows the total of agent and judge cost, with the two parts under it, and
  says `judge cost not reported` when judge calls ran and none reported a cost. The `time` group
  gains a wall time tile (end minus start), so a gap between wall time and agent plus judge time
  can be seen.

### 20.6 The call

`diff` gains `call`: `better`, `worse` or `cannot tell`, by the rule the app already uses: better
or worse only when the difference is outside the noise floor and its interval leaves out zero.
JSON has the key `call`; the text output's first line is `call: ...`. `noise_floor.verdict` stays.
With no saved noise floor the call is `cannot tell` and the text says a noise floor is missing.

### 20.7 Small things

- The side bar shows the workspace title under the mark only when it differs from the default
  title, so `Triana Evals` is not written twice.

### 20.8 Install script on a managed Python

A clean-account install test showed the last fallback (`python3 -m pip install --user`) fails on a
Python marked externally managed (PEP 668: Homebrew, Debian, Ubuntu). From this step, when neither
`uv` nor `pipx` is found, `install.sh`:

- creates a private virtual environment at `${XDG_DATA_HOME:-$HOME/.local/share}/triana-evals/venv`
  with `python3 -m venv` (replacing one that is already there), and installs the package into it
  with that environment's own `pip`;
- links the command at `$HOME/.local/bin/triana-evals` (creating the folder; replacing an older
  link), and prints a note naming that folder when it is not on `PATH`;
- never calls `pip install --user` and never passes `--break-system-packages`;
- exits non-zero with one `error:` line when `python3 -m venv` fails, naming the missing piece
  (on Debian and Ubuntu, the `python3-venv` package).

### 20.9 Clarifications and two gaps found while building step 16

Readings fixed by the frozen tests:

- Resume: the setting given is "scrubbed" unless `--no-scrub` is passed, and a resume whose setting
  differs from the run's is refused in both directions. A manifest written before this step (no
  `scrubbed` key) is the one exception: it resumes as not scrubbed with or without `--no-scrub`.
- Rejudge: the copy's `judge.jsonl` follows the copied `scrubbed` value. The warning is one line on
  standard error. A source that is not scrubbed never gives the warning.
- `withheld` is always present: on `diff` an object with both counts, on `tasks health` a count per
  flag, on `metrics` one integer (the per-task rows left out). With `--include-held-out` the counts
  are zero.
- `judge_cost_reported` is a list of two integers: trials with a judge cost, then trials that made
  a judge call (a trial made one when its `judge_latency_ms` is not null). In `metrics` both judge
  cost keys sit in `guardrails`; in `/api/data` they sit on the eval run row.
- `--scrub-field` together with `--no-scrub`, and an empty `--scrub-field`, are refused with exit 2.
- `tasks health` text begins `set version V: counted N eval run(s): ID, ...` (`-` when none).

Two gaps closed in this step:

- **Held-out ids in the rest of `diff`.** Unless `--include-held-out` is given, `diff` also leaves
  held-out tasks out of the per-task rows of its `a` and `b` blocks and out of `only_a` and
  `only_b`, in text and JSON. `withheld` gains `per_task` (rows left out, counted over both blocks)
  and `only_a` and `only_b` (ids left out of each list). Totals still use all tasks.
- **Scrub field names are recorded.** The manifest gains `scrub_fields` (a sorted list, empty when
  none). `run --resume` applies the recorded names and refuses, with exit 2, a `--scrub-field` set
  that differs from them; giving none on resume is accepted. `rejudge` copies the list. A manifest
  without the key reads as an empty list.

Known limit, not fixed: a grader reason gets the email and phone scrub only, so a value of a
`--scrub-field` key can still appear inside a reason (for example of a `state` grader).

Health scope also changes one step 7 rule: a re-judged copy no longer counts as one more eval run
in `tasks health`.
