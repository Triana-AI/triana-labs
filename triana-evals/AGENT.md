# Guide for a coding agent using Triana Evals

Read this before you wire an agent into Triana Evals. `SPEC.md` is the full contract; this file is
the short working guide. It is for any coding agent, from any provider.

## 1. Who does what

- **The tool counts.** It stores tasks, runs them, saves every trial, and does the arithmetic. It
  makes no model call and no network call.
- **You supply the intelligence.** You write the wrapper around the agent under test, turn real
  conversations into tasks, write the checks, write the judge wrapper, read failures and sort them.
- **A human owns the truth.** Human labels and the decision to ship come from a person, not from you.

## 2. Rules you must not break

1. **You are never the judge.** The judge is a separate model reached through a provider API, with a
   pinned version and a fixed prompt (section 5). Your own model changes when your vendor updates
   you. If you graded, scores from two different weeks could not be compared.
2. **Unknown is not pass or fail.** A trial that broke (timeout, bad JSON, cut-off output) is an
   error row. Never turn an error into a fail or a pass inside a wrapper.
3. **Never edit files under `runs/`.** Use `triage` to record a cause. Use `run --resume` to finish a
   run.
4. **Change tasks only through `tasks add / edit / retire`, with a real reason.** Never loosen a
   check so that a run passes.
5. **Do not read held-out failures.** `show` withholds them, and `diff`, `tasks health` and `metrics`
   leave out the ids of held-out tasks and give only how many they left out, under `withheld`. In
   `diff` that covers the flip lists, the per-task rows of both eval runs and `only_a` / `only_b`;
   the totals and the paired difference still use every task. Do not pass `--include-held-out`
   unless the human asks.
6. **Label honestly.** `--who` names who really graded. If you grade, use a name that says a model
   did it. Never record your grade under a person's name.
7. **Nothing private goes into Git.** Real traces, model outputs, run folders and credentials stay
   outside the repository. Read keys from the environment. Never print a key.

## 3. Wrap the agent under test

A socket is a shell command. The tool writes one JSON object to its standard input and reads one
JSON object from its standard output.

Request: `{schema, socket: "agent", trial_id, reset, task_id, context, messages}`.
Response: `{reply, tool_calls, cost_usd, latency_ms, end_state}`. Only `reply` is required.

```python
"""Agent socket: read one request on stdin, print one response on stdout."""

import json
import sys

request = json.load(sys.stdin)
last_user = request["messages"][-1]["text"]
# Replace this block with a call to the real agent.
reply = "Your order is on its way." if "order" in last_user.lower() else "Can you say more?"
json.dump({"reply": reply, "tool_calls": [], "cost_usd": 0.0, "latency_ms": 1}, sys.stdout)
```

- Print only the JSON object on standard output. Send logs to standard error.
- When the agent breaks, exit non-zero with a short message on standard error. Do not invent a reply.
- **Saved runs are scrubbed.** `run` grades the reply as it came, then replaces emails and phone
  numbers with `[email]` and `[phone]` in everything it saves: the reply, tool call arguments and
  results, end state, grader reasons, `judge.jsonl` and error details. `--scrub-field NAME` also
  replaces the value of every key `NAME` in saved tool calls and end state with `[scrubbed]`.
  `--no-scrub` saves everything as it came; use it only when the human asks. The manifest records
  `scrubbed` and the sorted `scrub_fields`. `run --resume` keeps the run's setting and its field
  names: it refuses the other setting and a different set of `--scrub-field` names, and accepts
  none. An eval run made before saved runs were scrubbed resumes as not scrubbed, with or without
  `--no-scrub`. `rejudge` copies both. A grader reason gets only the email and phone scrub, so a
  `--scrub-field` value can still appear in a reason. The app marks a run that is not scrubbed.
- Report `cost_usd` and `latency_ms` when you can. Report `tool_calls` as
  `[{name, arguments, result}]` and `end_state` if the tasks use `tool_*` or `state` checks.
- Call the agent the way production calls it: same prompt, same tools, same model route. Say in the
  run `--note` anything that differs.
- Keep the wrapper outside the tool's source. A new agent must need zero changes to the tool.
- **Smoke-test the wrapper by hand before any run.** Pipe one request into it and read the answer:

  ```sh
  echo '{"schema":"triana-evals/1","socket":"agent","trial_id":"t/x/0","reset":true,"task_id":"x","context":null,"messages":[{"role":"user","text":"hello"}]}' | python3 agent.py
  ```

  The output must be one JSON object with a `reply`. A call fails when the command exits non-zero,
  runs past `--timeout` (default 120 seconds per call), prints something that is not a JSON object,
  or leaves out `reply`. A failed trial becomes a trial with no verdict, not a fail.

## 4. Write tasks

A task is a real conversation cut at a user message, plus checks on the agent's next reply.

```json
{
  "schema": "triana-evals/1",
  "id": "order-status-1",
  "kind": "replay",
  "conversation": [{"role": "user", "text": "Where is my order?"}],
  "checks": [
    {"id": "mentions_order", "kind": "contains", "value": "order"},
    {"id": "answers_question", "kind": "judge",
     "question": "Does the reply tell the user where the order is?"}
  ],
  "tags": ["orders"]
}
```

Build tasks from real conversations, not from imagination:

```sh
triana-evals import --adapter chat-jsonl --in export.jsonl --out ./traces
triana-evals tasks from-trace ./traces/<id>.json --list
triana-evals tasks from-trace ./traces/<id>.json --cut <index> --id <task-id> \
  --checks checks.json --reason "why this case matters" --set ./set
```

`import` needs `--adapter`, `--in` and `--out`; it needs no `--set`.

- `--adapter chat-jsonl`: `--in` is one file with one conversation per line:
  `{"id": ..., "messages": [{"role", "content" or "text", "tool_calls"?}], "meta"?: {...}}`. A line
  without an `id` becomes `line-<n>`.
- `--adapter tau2`: `--in` is a folder that holds `tasks/<n>/attempts/<attempt>/tau2-results.json`
  files. Each simulation in them becomes one trace.
- Output: one file `<id>.json` per conversation in `--out`, marked `scrubbed: true`. Emails and
  phone numbers are already replaced before anything is written. `--scrub-field NAME` also replaces
  the value of every key `NAME` in tool calls and trace meta with `[scrubbed]`.
- A bad line or file stops the import with exit code 2 and names the line or file.

`tasks from-trace` has two forms. With `--list` it prints every message of the trace with its index.
With `--cut` it adds a replay task whose conversation is messages 0 up to and including the cut.
`--cut` must be the index of a user message; an assistant message is refused. Also needed: `--id`,
`--checks` (a JSON file holding a list of checks), `--reason` and `--set`. Optional: `--tags` (comma
separated), `--split` (`tune`, `held_out` or `regression`), `--context` (a JSON file with the task's
context object). A trace that was not scrubbed is refused unless you pass `--allow-unscrubbed`.

| Check kind | Fields beside `id`, `kind`, `scope` | Passes when |
|---|---|---|
| `contains`, `not_contains` | `value`, `case_sensitive` | the text has, or does not have, the value |
| `regex` | `pattern` | the pattern is found in the text |
| `tool_called` | `name`, optional `arguments`, optional `times` | the tool was called with those arguments |
| `tool_not_called` | `name` | the tool was not called |
| `tool_order` | `names` | the tools were called in that order |
| `max_turns` | `value` | assistant messages are at most that many |
| `state` | `expect` | every key equals the agent's `end_state` |
| `judge` | `question` | the judge answers yes |

`scope` is `reply` (default: the new reply only) or `conversation` (everything including the reply).

Each check also needs a unique `id` and a `kind` from the table. A check with a field that its kind
does not have is refused when you add the task. A `tool_called` check with `times` passes only when
the call count equals `times`; without it, one matching call is enough. A `tool_order` check allows
other calls between the named tools.

- **Prefer code checks.** They are free, exact and never drift. Use a `judge` check only for what
  code cannot decide.
- **Write each check from the set of acceptable replies at that cut.** At many cut points an honest
  reply is a clarifying question. A check that only passes the final answer will fail good replies.
- **Watch for scrub placeholders.** `import` replaces emails and phone numbers with `[email]` and
  `[phone]`. A cut conversation can then become unanswerable: if the user's message was only an
  email, the agent can no longer identify the user and the task fails for a reason that has nothing
  to do with the agent. The tool prints a `warning:` when a task holds a placeholder. Check every
  cut task for placeholders before you run the baselines. Pick another cut, or retire the task.
- **Cut the conversation before the decision you want to test.** If the user has already confirmed
  the action, the task cannot see a change in how the agent asks for confirmation.
- **One judge question tests one thing, with a yes or no answer.** No scores from 1 to 5.
- `import` does not catch names, addresses or unformatted phone numbers, so read a sample before
  you share anything.
- Decide the split before the first run: `tasks split --held-out 0.3 --seed 1 --reason "..."`. A
  split changes the set version, and runs of an older set version stop counting in `tasks health`.

## 5. The judge

The judge is the measuring instrument. If it changes, the old and new numbers measure different
things.

**Build it like this:**

- A wrapper that makes one call to a provider API. Request: `{schema, socket: "judge", question,
  text}`. Response: `{grade: "pass" | "fail", reason, raw, cost_usd}`. `raw` and `cost_usd` are
  optional.
- **Return `cost_usd`: what the call cost, as a number.** It is saved in `judge.jsonl`, summed per
  trial as `judge_cost_usd`, and shown beside the agent cost in `metrics` and the app. Any type
  other than a number makes the call fail.
- **Return `raw`: the model's reply exactly as the wrapper received it.** The tool saves it in the
  eval run's `judge.jsonl`, so the reply can be read later in the app. Without it the app shows the
  grade and reason only. `raw` must be a string; any other type makes the call fail.
- **Pin the exact model version.** Use a dated snapshot id, or a deployment with automatic version
  upgrade turned off. Do not use a floating name such as "latest".
- **Keep the judge prompt in a file** and never build it from changing text such as dates.
- **Fix the settings:** temperature 0 and a seed where the model accepts them, a fixed output limit.
- **Use a different model family from the agent under test** when you can. Judges tend to favour
  answers from their own family.

**Write a lock file and pass it with `--judge-lock`.** The lock file names what the judge is:

```json
{
  "schema": "triana-evals/1",
  "provider": "<provider>",
  "model": "<model id>",
  "model_version": "<dated version>",
  "prompt_file": "judge_prompt.txt",
  "settings": {"max_completion_tokens": 600},
  "upgrade_policy": "no auto-upgrade"
}
```

```sh
--judge "python3 judge.py judge.lock.json" --judge-lock judge.lock.json
```

- The tool hashes the prompt file itself and stores the lock in the run. The judge identity covers
  the command, the model, the version, the prompt file's bytes and the settings. Change any of them
  and the identity changes.
- Make the wrapper read the model, the settings and the prompt from the same lock file, so the lock
  and the real call cannot drift apart.
- Make the wrapper compare the model version the provider reports with the lock, and exit non-zero
  when they differ. A silent upgrade then becomes a loud error and not a quiet change in scores.
- A judge without a lock still runs, but `diff` marks the comparison `judge_unpinned`.

**When the judge changes for any reason** (you edited the prompt, the provider retired the version):

1. `diff` refuses to compare a run graded by the old judge with a run graded by the new one.
2. Do not run the agent again. Grade the old run's saved transcripts with the new judge:
   `triana-evals rejudge <old-run> --run-id <old-run>-j2 --judge "$JUDGE" --judge-lock judge.lock.json`
   Then compare the re-judged runs with each other. The new run copies the old run's scrub
   setting. On a scrubbed run the new judge sees `[email]` and `[phone]`, not the original values,
   and `rejudge` prints one `warning:` line when a saved reply holds such a placeholder.
3. Save a new noise floor from two runs that both carry the new judge.
4. Measure the new judge against the human labels again with `agree` before you trust it.
5. `--allow-judge-mismatch` exists for looking, not for reporting. Never report a difference
   measured across two judges.

**Measure the judge before you trust it:**

- Ask the human for labels on about 50 judge decisions, graded without seeing the judge's verdict:
  `triana-evals label-queue <run> --out sheet.json --set ./set` writes a sheet with the question and
  the text the judge saw, about half passes and half fails, in shuffled order, with the verdict left
  out. The human fills each `grade` with `pass` or `fail`. Then
  `triana-evals label --from sheet.json --who <their name> --set ./set` and read `agree`.
- Do not fill the sheet yourself and do not tell the human what the judge said.
- When a check is reworded, labels given for the old wording are dropped by `agree` and counted as
  `stale`. Ask for new labels; do not edit old ones.
- Look at the two error kinds, not only the agreement count. On a set where most trials pass, a
  judge that always says "pass" agrees most of the time and catches nothing.
- Run the judge on the same trials more than once and count how many verdicts flip. A pinned judge
  is still not perfectly repeatable.

## 6. The working loop

```sh
triana-evals tasks add task.json --reason "first task" --set ./set
triana-evals run --set ./set --agent "$AGENT" --judge "$JUDGE" --k 3 --label base --run-id base-1
triana-evals run --set ./set --agent "$AGENT" --judge "$JUDGE" --k 3 --label base --run-id base-2
triana-evals diff base-1 base-2 --set ./set --save-noise-floor
# change the agent, then:
triana-evals run --set ./set --agent "$AGENT" --judge "$JUDGE" --k 3 --label change --run-id change-1
triana-evals diff base-1 change-1 --set ./set
triana-evals show change-1 --set ./set   # or open the failing trials in the app, section 9
triana-evals triage change-1 <task_id> <trial> <bucket> --set ./set
triana-evals tasks health --set ./set --label change
```

- **Dry-run first.** Before the baselines, run the unchanged agent once with `--k 1`, read every
  failure with `show`, and fix or retire tasks that fail for a reason outside the agent (a broken
  cut, a placeholder, a check that rejects a good reply). Fixing a task after the baselines means
  running the baselines again.
- `run` without `--split` runs every active task, every part including the held-out part. While you
  iterate, pass `--split tune` (the everyday part). Run the held-out part only for the final
  comparison. `--split` also accepts `held_out` and `regression`.
- **Estimate the time before you start.** Trials run one at a time, one after the other. The time is
  about the number of tasks times `--k` times the time of one trial (the agent call plus every model
  judge call). Time one trial first with a single task and `--k 1`. Each socket call may take up to
  `--timeout` seconds (default 120).
- `run` writes one line per finished trial to standard error and its summary line to standard
  output only at the end. If your shell tool shows only standard output, you will see nothing until
  the run is over; read standard error to follow it.
- **Open the failing trials and read them before you change the agent.** For each failing trial read
  the conversation, which graders failed and their reasons, and for a model judge the question and
  the raw reply. Use the app (section 9) or the read routes (section 9.5). Decide the cause first:
  the agent, the grader, the wrapper or the task. Then change only what the cause points to.
- Two baseline runs of the same agent come first. They give the noise floor.
- Read every failed transcript before you call a result. File each failure under one bucket:
  `agent_gap` (the agent is wrong), `grader_disagreement` (the check is wrong), `harness` (the
  wrapper or setup broke), `bad_task` (the task is unfair or unclear), `chance` (it passes on other
  trials).
- `tasks health` counts complete eval runs of the current suite version and leaves out re-judged
  copies. `--label LABEL` (repeatable) counts only eval runs with that agent label. It names the
  eval runs it counted (`counted N eval run(s): ...`; `runs_counted` in JSON).
- Every command except `app` accepts `--json` for one JSON object you can parse.

## 7. How to read and report a result

- Give every rate with its numerator and denominator, and give the error count beside it.
- The first line of `diff` is the call: `call: better`, `call: worse` or `call: cannot tell`
  (`call` in JSON). It is `better` or `worse` only when the difference is outside the noise floor
  and its interval leaves out zero. With no saved noise floor it is `cannot tell` and the line says
  the noise floor is missing.
- Report the paired difference with its interval. If the interval includes zero, say the direction
  is not established, even when the verdict says `outside`.
- The noise floor is the 95% half-width of the difference between the two baseline runs: how far
  the average can move when nothing changed. `inside` means the change is not larger than that.
  With few tasks the floor is wide and most changes read `inside`; that is the honest answer, and
  the fix is more tasks or more trials, not a different statistic.
- A noise floor from one pair of runs is still weak evidence.
- Check `tasks health`. If most tasks are `always_pass`, the set cannot see most changes. Say so.
- If the error count is high, fix the wrapper or the limits and run again before you compare.
- Say which judge graded the run and how well that judge agreed with human labels, or say "judge not
  measured against a human".

## 8. Limits of this version

- Replay only: one agent reply per task. There is no simulated user.
- The tool trusts the lock file. It cannot check that the wrapper really calls the model the lock
  names; the wrapper must check that itself.
- The tool does not repeat judge calls or measure judge noise. Re-judge the same run twice with the
  same judge and `diff` the two to see it.
- No parallel trials. A half-written last line in `trials.jsonl` is not repaired.

## 9. The app: seeing and reading the results

### 9.1 Start it

```sh
triana-evals app --config workspace.json
triana-evals app --set ./set
triana-evals app --set main=./set --set helper/main=./other-set
```

- `--set` takes `DIR`, `NAME=DIR` or `AGENT/NAME=DIR`. `NAME` is the display name of the evaluation
  suite. `AGENT` groups suites under one agent. With no agent part, the display name is also the
  agent name. Display names must be unique. An empty agent or name part is refused.
- `--config FILE` reads a workspace file so you do not retype the suites. Its shape:

  ```json
  {"schema": "triana-evals/1", "title": "optional page title",
   "agents": [{"name": "my-agent", "suites": [{"name": "main", "dir": "./set"}]}]}
  ```

  A relative `dir` is read from the folder that holds the file. You may give `--config` and `--set`
  together; the `--set` suites come after the file's. Give at least one of them.
- Other options: `--title`, `--port` (default 8765; 0 lets the system choose) and `--no-open`.
  Without `--no-open` it opens a browser. It prints `triana-evals app: http://127.0.0.1:PORT/`.
  Run it as a background process and stop it by its process id when you are done.
- It serves only on `127.0.0.1`. It is read-only: it never writes to a suite directory and it
  accepts only GET requests. A new eval run shows up after a refresh; nothing needs rebuilding.

### 9.2 The views

Pick the agent and the suite in the side bar. The top strip names the suite and its version, the
tasks by part, the graders and the trials per task. It holds the two eval runs being compared,
"before" and "after".

| View | The question it answers |
|---|---|
| Overview | Did the change help, and can you trust that number? |
| History | How did each number move over the eval runs, and where did the suite version or the model judge change? |
| Tasks | Which tasks went from pass to fail, or from fail to pass, and how did each task do in every eval run? |
| Graders | Which grader moved, and how well does each model judge agree with human labels? |
| Eval runs | What happened in one eval run, task by task and trial by trial? |

**How the default pair is chosen.** Only complete eval runs that are not re-judged copies are
chosen. With a baseline marked, "before" is the baseline and "after" is the latest eval run started
after it with a different agent (identity or label); when there is none, the latest other eval run.
With no baseline, "after" is the latest eval run and "before" is the latest earlier eval run with a
different agent; when there is none, the eval run just before it. With fewer than two such eval runs
there is no default pair and the page says what is missing.

### 9.3 Baseline and coverage

- `triana-evals baseline RUN_ID --set DIR` marks a complete eval run as the baseline. It replaces an
  earlier mark. `baseline --set DIR` shows the mark. `baseline --clear --set DIR` removes it. Mark
  the baseline once your two baseline runs agree, so later eval runs are compared with it.
- An optional `coverage.json` in the suite directory says what the suite should cover:
  `{"schema": "triana-evals/1", "categories": [{"name": "refunds", "tags": ["refund"]}]}`. A category
  is covered when at least one active task carries one of its tags. The Overview shows covered of
  total. Without the file it shows "not declared".

### 9.4 Reading one eval run

In the Eval runs view:

1. The list shows every eval run. Choose one to open its run page: settings, pass rate, trials with
   no verdict, time and cost, and a table with one row per task. The cost tile adds agent and judge
   cost and shows both parts; it says `judge cost not reported` when judge calls ran and none
   reported a cost. The wall time tile (end minus start) sits beside agent and judge time, so time
   spent outside both shows as a gap. An eval run saved with `--no-scrub` is marked `not scrubbed`.
2. Choose a task. A side panel opens with its trials, each with its verdict.
3. Choose a trial. The panel shows, in this order: the graders, each with pass or fail and its
   reason; for a model judge also the question and the raw reply (when your judge socket returned
   `raw`); the conversation turn by turn with tool calls; and the task. A trial with no verdict
   shows its error reason and detail instead of graders.

The held-out part never shows task ids or text, only counts.

### 9.5 The same data without a browser

An agent can read the data from the running app. All routes are GET. The `Host` header must be
`127.0.0.1:PORT` or `localhost:PORT`; any other host gets 403.

| Route | Returns |
|---|---|
| `/api/data` | Every number the overview shows: eval runs, pass rates, noise floor, baseline, default pair, health counts, coverage. No conversation text and no held-out task ids. |
| `/api/run?suite=NAME&run=RUN_ID` | One eval run: settings, the judge identity and lock, and each non-held-out task with its trials (verdict, failed graders, cost, time, turns, error reason). The held-out part is counts only. |
| `/api/trial?suite=NAME&run=RUN_ID&task=TASK_ID&trial=N` | One trial: the task, the transcript, each grader's result and reason, the model judge's question and raw reply, and the error if there is one. |

`NAME` is the display name from `/api/data`. Errors: 400 for a missing or repeated parameter or a
bad trial number; 404 for an unknown suite, eval run, task or trial; 403 `held-out task` when you ask
for a trial of a held-out task. Do not ask for held-out trials; the rule in section 2 still holds.

### 9.6 A snapshot file

`triana-evals dashboard --out report.html --config workspace.json` (or `--set` as above) writes one
HTML file with the data embedded. It opens from disk and makes no network request. It is a snapshot:
it holds no conversation text and never names a held-out task, so it is safe to share while you
tune. It cannot open eval runs or trials; only the app can. `--force` replaces an existing file.

## 10. Time limit of a pattern grader

A pattern grader (`regex`) that runs longer than 5 seconds gives a trial with no verdict, never a
pass or a fail. Change the limit with `--check-timeout SECONDS` on `run`, `rejudge` and
`grade-traces`. If a grader times out, rewrite the pattern; do not raise the limit to hide it.
