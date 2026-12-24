# Triana Evals

A small command-line tool that runs evals on conversational agents and keeps the eval task set
honest over time. Plain code: it makes no model calls of its own. Your agent and, if you want one,
your judge are shell commands that read one JSON object on stdin and print one on stdout.

`SPEC.md` is the contract. `BUILD_LOG.md` records what was built, verified and redone at each step.
`AGENT.md` is the working guide for a coding agent that wires an agent into this tool.

## Commands

| Command | What it does |
|---|---|
| `tasks add / edit / retire / list` | Maintain the task set; every change gets a changelog line and a new set version |
| `tasks split / health / graduate` | Hold tasks out, flag always-pass / always-fail / flaky tasks, move settled tasks to the regression split |
| `run`, `run --resume` | Run each task k times through the agent command; save one row per trial; errors are never counted as pass or fail |
| `metrics` | Pass rate with numerator and denominator, pass@k, pass^k, interval, cost, latency, turns |
| `diff A B` | Paired difference, flips, noise-floor verdict, failures by triage bucket; refuses runs graded by different judges |
| `rejudge` | Grade a finished run's saved transcripts again with a new judge, without calling the agent |
| `import` | Turn an export into trace files, scrubbing emails and phone numbers first |
| `grade-traces` | Apply checks to imported traces without calling an agent |
| `tasks from-trace` | Build a task from an imported trace, cut just before the reply you want to test |
| `label-queue`, `label`, `agree` | Write a blind sheet of judge decisions for a person to grade, record the grades, and measure how often each check agrees with them; labels made before a check was reworded are reported as stale |
| `show`, `triage` | Read failed trials (held-out ones withheld) and file each under a cause |
| `dashboard` | Write one HTML page for one or more sets: runs, pass rates with intervals, noise floor, where the time went, task-by-run grid; no network, no conversation text |

## Install

```sh
./install.sh
```

Run it from anywhere; it installs the `triana-evals` command from the folder it sits in, with
`uv tool install` when `uv` is found, else `pipx install`, else `python3 -m pip install --user`.
It needs Python 3.11 or newer and never uses `sudo`. Check the install with `triana-evals --help`;
the guide for a coding agent is `AGENT.md`.

## Try it

```sh
uv sync
uv run triana-evals tasks add task.json --reason "first task" --set ./myset
uv run triana-evals run --set ./myset --agent "./my_agent.sh" --k 3 --label v1 --run-id v1-a
uv run triana-evals metrics v1-a --set ./myset
```

## Checks before a commit

```sh
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q
uv run --python 3.13 pytest -q
```

Pin the judge with `--judge-lock FILE` (provider, model, version, prompt file, settings); see `AGENT.md` section 5.

Real traces, model outputs and credentials never go in this repository.

## Licence

MIT. See `LICENSE`.
