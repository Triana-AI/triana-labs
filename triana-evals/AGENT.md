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

- **Prefer code checks.** `contains`, `not_contains`, `regex`, `tool_called`, `tool_not_called`,
  `tool_order`, `max_turns`, `state` are free, exact and never drift. Use a `judge` check only for
  what code cannot decide.
- **Cut the conversation before the decision you want to test.** If the user has already confirmed
  the action, the task cannot see a change in how the agent asks for confirmation.
- **One judge question tests one thing, with a yes or no answer.** No scores from 1 to 5.
- Import real conversations with `import` first. It replaces emails and formatted phone numbers. It
  does not catch names, addresses or unformatted phone numbers, so read a sample before you share
  anything.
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
- Write a `judge.lock.json` beside the wrapper: provider, model id, model version, upgrade policy,
  SHA-256 of the prompt file, settings, and the date.

**Put the judge's version into the command.** The tool's judge identity is a hash of the command
string only. It cannot see the model or the prompt behind the command. So name them in the command:

```sh
--judge "python3 judge.py --judge-id <provider>:<model-and-version>:<first 8 of prompt hash>"
```

The wrapper can ignore that argument. When the model, the prompt or a setting changes, change the
id. Then `diff` prints `warning: judge_differs` and `run --resume` refuses to mix the two judges.

**When the judge changes for any reason** (you edited the prompt, the provider retired the version):

1. Do not compare a run graded by the old judge with a run graded by the new one. Run the baseline
   again with the new judge, then compare.
2. Save a new noise floor from two runs that both used the new judge.
3. Measure the new judge against the human labels again with `agree` before you trust it.

**Measure the judge before you trust it:**

- Ask the human for labels on at least 50 trials, about half passes and half fails, graded without
  seeing the judge's verdict. Record them with `label`, then read `agree`.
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

- Two baseline runs of the same agent come first. Their difference is the noise floor.
- Read every failed transcript before you call a result. File each failure under one bucket:
  `agent_gap` (the agent is wrong), `grader_disagreement` (the check is wrong), `harness` (the
  wrapper or setup broke), `bad_task` (the task is unfair or unclear), `chance` (it passes on other
  trials).
- Every command accepts `--json` for one JSON object you can parse.

## 7. How to read and report a result

- Give every rate with its numerator and denominator, and give the error count beside it.
- Report the paired difference with its interval. If the interval includes zero, say the direction
  is not established, even when the verdict says `outside`.
- A noise floor from one pair of runs is weak. When the pair agrees exactly it is 0 and every
  difference looks real.
- Check `tasks health`. If most tasks are `always_pass`, the set cannot see most changes. Say so.
- If the error count is high, fix the wrapper or the limits and run again before you compare.
- Say which judge graded the run and how well that judge agreed with human labels, or say "judge not
  measured against a human".

## 8. Limits of this version

- Replay only: one agent reply per task. There is no simulated user.
- Judge identity is the hash of the command string and nothing else.
- `diff` across two judges warns but still prints a verdict. `--save-noise-floor` does not check that
  both runs used the same judge. Check both yourself.
- No parallel trials. A half-written last line in `trials.jsonl` is not repaired.
