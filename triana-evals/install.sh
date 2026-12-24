#!/bin/sh
# Install the triana-evals command from the package directory this script sits in.
# It uses uv when found, else pipx, else pip for the current user. It never uses sudo, and the
# only things it downloads are Python packages, through the chosen installer.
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
    echo "installing with python3 -m pip install --user"
    python3 -m pip install --user "$here"
    echo "note: if the command is not found, add the user scripts folder to PATH:"
    python3 -c 'import sysconfig; print("  " + sysconfig.get_path("scripts", "posix_user"))'
fi

echo
echo "installed. Check it with: triana-evals --help"
echo "Agent guide (how a coding agent wires an agent into this tool): $here/AGENT.md"
