"""Step 9 acceptance tests: the install script and README (SPEC section 13.4).

The script is never run. It is read, and checked with `sh -n` (syntax only).

Spec readings chosen: "never uses sudo" and "never downloads" are checked on the script's lines
that are not comments, so a comment saying "no sudo" does not trip them; the three installers are
found by their first occurrence in the file, which must be in the stated order.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.sh"


def script_text() -> str:
    assert SCRIPT.is_file(), "install.sh is missing at the package root"
    return SCRIPT.read_text(encoding="utf-8")


def code_lines() -> str:
    return "\n".join(
        line for line in script_text().splitlines() if not line.lstrip().startswith("#")
    )


def test_script_exists_and_is_executable() -> None:
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK)


def test_script_is_posix_sh_and_parses() -> None:
    first = script_text().splitlines()[0]
    assert first in ("#!/bin/sh", "#!/usr/bin/env sh")
    proc = subprocess.run(["sh", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_installers_are_named_in_the_stated_order() -> None:
    # SPEC 20.8: the third installer is a private virtual environment, not `pip install --user`.
    text = script_text()
    uv = text.find("uv tool install")
    pipx = text.find("pipx install")
    venv = text.find("python3 -m venv")
    assert -1 not in (uv, pipx, venv)
    assert uv < pipx < venv


def test_script_never_uses_sudo() -> None:
    assert not re.search(r"\bsudo\b", code_lines())


def test_script_downloads_nothing_itself() -> None:
    assert not re.search(r"\b(curl|wget|fetch)\b", code_lines())
    assert "http://" not in code_lines()
    assert "https://" not in code_lines()


def test_script_checks_the_python_version_and_says_how_to_verify() -> None:
    text = script_text()
    assert "3.11" in text
    assert "triana-evals --help" in text
    assert "AGENT.md" in text


def test_readme_has_an_install_section_with_the_command() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    heading = re.search(r"^#{1,6}\s+Install\b.*$", readme, re.MULTILINE)
    assert heading is not None
    assert "install.sh" in readme[heading.end() :]


@pytest.mark.parametrize("name", ["install.sh"])
def test_script_sits_at_the_package_root_beside_pyproject(name: str) -> None:
    assert (ROOT / "pyproject.toml").is_file()
    assert (ROOT / name).parent == ROOT


# ------------------------------------------------------------ SPEC 20.8: managed Python


def test_script_never_uses_pip_user_or_break_system_packages() -> None:
    assert "--user" not in code_lines()
    assert "--break-system-packages" not in script_text()


def test_script_builds_a_private_venv_and_links_the_command() -> None:
    code = code_lines()
    assert re.search(r"XDG_DATA_HOME:-\$HOME/\.local/share\}?/triana-evals/venv", code)
    assert re.search(r"\$HOME/\.local/bin", code)
    assert "triana-evals" in code
    assert re.search(r"\bln\b", code)
    assert "pip" in code and "venv" in code
    assert "python3-venv" in script_text()


def test_script_fails_with_one_error_line_when_venv_cannot_be_made(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake = fake_bin / "python3"
    fake.write_text(
        '#!/bin/sh\nif [ "$1" = "-m" ] && [ "$2" = "venv" ]; then\n'
        '  echo "no ensurepip" >&2\n  exit 1\nfi\nexit 0\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    for tool in ("dirname", "mkdir", "rm", "ln", "cat"):
        found = next(
            (Path(d) / tool for d in ("/bin", "/usr/bin") if (Path(d) / tool).exists()), None
        )
        assert found is not None, tool
        (fake_bin / tool).symlink_to(found)
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": str(fake_bin)}  # no uv, no pipx, no XDG_DATA_HOME
    proc = subprocess.run(
        ["/bin/sh", str(SCRIPT)], capture_output=True, text=True, env=env, check=False, timeout=60
    )
    assert proc.returncode != 0
    errors = [line for line in proc.stderr.splitlines() if line.startswith("error:")]
    assert len(errors) == 1, proc.stderr
    assert "venv" in errors[0]
    assert "installed." not in proc.stdout
