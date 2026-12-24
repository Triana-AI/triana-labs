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
5. **Do not read held-out failures.** `show` withholds them. Do not pass `--include-held-out` unless
   the human asks.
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
- Report `cost_usd` and `latency_ms` when you can. Report `tool_calls` as
  `[{name, arguments, result}]` and `end_state` if the tasks use `tool_*` or `state` checks.
- Call the agent the way production calls it: same prompt, same tools, same model route. Say in the
  run `--note` anything that differs.
- Keep the wrapper outside the tool's source. A new agent must need zero changes to the tool.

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

`--list` prints every message with its index. `--cut` is the index of the user message the agent
must answer next. `checks.json` is a JSON list of checks.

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

- **Prefer code checks.** They are free, exact and never drift. Use a `judge` check only for what
  code cannot decide.
- **Write each check from the set of acceptable replies at that cut.** At many cut points an honest
  reply is a clarifying question. A check that only passes the final answer will fail good replies.
- **Watch for scrub placeholders.** `import` replaces emails and phone numbers with `[email]` and
  `[phone]`. If the user's message was only an email, the agent can no longer identify the user and
  the task fails for a reason that has nothing to do with the agent. The tool prints a `warning:`
  when a task holds a placeholder. Pick another cut, or retire the task.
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
  text}`. Response: `{grade: "pass" | "fail", reason}`.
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
   Then compare the re-judged runs with each other.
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
triana-evals show change-1 --set ./set
triana-evals triage change-1 <task_id> <trial> <bucket> --set ./set
triana-evals tasks health --set ./set
```

- **Dry-run first.** Before the baselines, run the unchanged agent once with `--k 1`, read every
  failure with `show`, and fix or retire tasks that fail for a reason outside the agent (a broken
  cut, a placeholder, a check that rejects a good reply). Fixing a task after the baselines means
  running the baselines again.
- `run` without `--split` runs every active task, held-out ones too. While you iterate, pass
  `--split tune`. Run the held-out tasks only for the final comparison.
- `run` prints one line per finished trial on standard error. Trials run one at a time, so a set
  with a model judge can take minutes.
- Two baseline runs of the same agent come first. They give the noise floor.
- Read every failed transcript before you call a result. File each failure under one bucket:
  `agent_gap` (the agent is wrong), `grader_disagreement` (the check is wrong), `harness` (the
  wrapper or setup broke), `bad_task` (the task is unfair or unclear), `chance` (it passes on other
  trials).
- Every command accepts `--json` for one JSON object you can parse.

## 7. How to read and report a result

- Give every rate with its numerator and denominator, and give the error count beside it.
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
- A re-judged run counts as one more run in `tasks health`, beside the run it came from.
- The tool does not repeat judge calls or measure judge noise. Re-judge the same run twice with the
  same judge and `diff` the two to see it.
- No parallel trials. A half-written last line in `trials.jsonl` is not repaired.

## Seeing the results on one page

`triana-evals dashboard --set NAME=DIR [--set NAME=DIR ...] --out report.html` writes one HTML file
that opens from disk. It shows each run's pass rate with its interval and the noise floor, the agent
time against the judge time, the slowest tasks, and one cell per task per run. It holds no
conversation text and never names a held-out task, so it is safe to open while tuning. Give several
`--set` values to compare sets side by side, for example one per coding agent.

A pattern check that runs longer than 5 seconds is counted as an error (unknown), never as a pass or
a fail. Change the limit with `--check-timeout SECONDS` on `run`, `rejudge` and `grade-traces`. If a
check times out, rewrite the pattern; do not raise the limit to hide it.
