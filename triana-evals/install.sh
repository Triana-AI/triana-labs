#!/bin/sh
# Install the triana-evals command from the package directory this script sits in.
# It uses uv when found, else pipx, else a private virtual environment linked into
# $HOME/.local/bin. It never uses sudo, never installs into the system Python, and the only
# things it downloads are Python packages, through the chosen installer.
set -eu

here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)

if ! command -v python3 >/dev/null 2>&1; then
    echo "error: python3 was not found; install Python 3.11 or newer first" >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    found=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')
    echo "error: triana-evals needs Python 3.11 or newer; python3 here is $found" >&2
    exit 1
fi

if command -v uv >/dev/null 2>&1; then
    echo "installing with uv tool install"
    uv tool install --no-python-downloads --force "$here"
elif command -v pipx >/dev/null 2>&1; then
    echo "installing with pipx install"
    pipx install --force "$here"
else
    # A Python marked externally managed (PEP 668) refuses user installs, so the package goes
    # into a virtual environment of its own, replaced on every install.
    venv=${XDG_DATA_HOME:-$HOME/.local/share}/triana-evals/venv
    bin_dir=$HOME/.local/bin
    echo "installing into a private virtual environment: $venv"
    mkdir -p "$(dirname -- "$venv")"
    rm -rf "$venv"
    if ! python3 -m venv "$venv"; then
        echo "error: python3 -m venv could not make $venv; the venv module or ensurepip is missing (on Debian and Ubuntu install the python3-venv package), or install uv or pipx" >&2
        exit 1
    fi
    "$venv/bin/python" -m pip install "$here"
    mkdir -p "$bin_dir"
    rm -f "$bin_dir/triana-evals"
    ln -s "$venv/bin/triana-evals" "$bin_dir/triana-evals"
    echo "linked $bin_dir/triana-evals"
    case ":$PATH:" in
        *":$bin_dir:"*) ;;
        *) echo "note: $bin_dir is not on PATH; add it to PATH to run triana-evals" ;;
    esac
fi

echo
echo "installed. Check it with: triana-evals --help"
echo "Agent guide (how a coding agent wires an agent into this tool): $here/AGENT.md"
