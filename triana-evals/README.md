# Triana Evals

A small command-line tool that runs evals on conversational agents and keeps the evaluation suite
honest over time. It makes no model calls of its own. Your agent and, if you want one, your model
judge are shell commands that read one JSON object on standard input and print one on standard
output.

`SPEC.md` is the contract. `BUILD_LOG.md` records what was built and verified at each step.
`AGENT.md` is the working guide for a coding agent that wires an agent into this tool.

## Install

```sh
./install.sh
```

It installs the `triana-evals` command from the folder it sits in, with `uv tool install` when `uv`
is found, else `pipx install`. With neither, it makes a private virtual environment at
`${XDG_DATA_HOME:-$HOME/.local/share}/triana-evals/venv`, installs the package into it, and links
the command at `~/.local/bin/triana-evals` (it says so when that folder is not on `PATH`). This
works on a Python marked externally managed (Homebrew, Debian, Ubuntu); on Debian and Ubuntu the
`python3-venv` package must be installed. It needs Python 3.11 or newer, never uses `sudo` and never
installs into the system Python. Check the install with `triana-evals --help`.

## Quick start

```sh
triana-evals tasks add task.json --reason "first task" --set ./myset
triana-evals run --set ./myset --agent "./my_agent.sh" --k 3 --label v1 --run-id v1-a
triana-evals metrics v1-a --set ./myset
triana-evals app --set ./myset
```

Every command has `--help`. Most commands also take `--json`.

## The app

`triana-evals app --set ./myset` (or `--config workspace.json`) serves a read-only page on
`127.0.0.1` with live data from your suite directories. It shows whether a change helped, how each
number moved over time, which tasks changed, and, for any trial, the conversation and what each
grader decided and why. A new eval run shows after a refresh.

`triana-evals dashboard --set ./myset --out report.html` writes the same page as one file with a
snapshot of the numbers. The snapshot holds no conversation text. `AGENT.md` section 9 has the
details.

## Checks before a commit

```sh
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest -q
uv run --python 3.13 pytest -q
```

Real traces, model outputs and credentials never go in this repository.

## Licence

MIT. See `LICENSE`. The fonts and icons of the app have their own licences, listed in
`THIRD_PARTY_NOTICES.md`.
