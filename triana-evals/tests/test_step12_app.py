"""Step 12 acceptance tests: workspace file, `app`, coverage, app-shell page (SPEC section 16).

Spec readings chosen (also listed in the author's report):
- A workspace file with a wrong `schema` value is not tested (the spec names no rule for it).
- Coverage category names may appear on the page; the held-out rule is tested on task ids and on
  the held-out tag used by the step 10 fixtures, never on coverage names.
- "No embedded data element content" means: no `triana-evals-data` element, or one that is empty.
- 15.5 wording is checked as in step 11: the words "set version" and "split" are absent from the
  static text, and "suite", "eval run" and "grader" are present.
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Any

import pytest
from conftest import cli, planned_run, snapshot, without_data_uris, write_json
from step9_support import dashboard, data_of
from step10_support import HELD, HELD_TAG, stamp
from step11_support import build_sets, mk, same_runs
from step12_support import (
    COVERAGE_CATEGORIES,
    EXPECTED_COVERAGE,
    App,
    agent_entry,
    app_exit,
    build_coverage_suite,
    config_file,
    coverage_file,
    http,
    interrupt,
)


def held_runs(ids: list[str]) -> list[Any]:
    """Runs for a suite with a held-out task: one count per task t1..t4, then the held-out one."""
    return [(i, [2, 1, 2, 0, 2], "complete") for i in ids]


# ------------------------------------------------------------ 16.1 workspace file


@pytest.fixture
def two(tmp_path: Path) -> tuple[Path, Path]:
    return mk(tmp_path / "w", "one", same_runs(["a1"])), mk(
        tmp_path / "w", "two", same_runs(["b1"])
    )


def dash(tmp_path: Path, *args: str | Path, cwd: Path | None = None) -> tuple[Any, Path]:
    out = tmp_path / "d.html"
    r = cli("dashboard", *args, "--out", out, cwd=cwd)
    assert "unrecognized arguments" not in r.stderr
    return r, out


def test_config_alone_gives_agents_suites_and_title(tmp_path: Path, two: tuple[Path, Path]) -> None:
    one, other = two
    cfg = config_file(
        tmp_path / "ws.json",
        [agent_entry("alpha", **{"Suite One": one}), agent_entry("beta", **{"Suite Two": other})],
        title="From file",
    )
    r, out = dash(tmp_path, "--config", cfg)
    assert r.returncode == 0, r.stderr
    data = data_of(out)
    assert data["title"] == "From file"
    assert data["agents"] == [
        {"name": "alpha", "sets": ["Suite One"]},
        {"name": "beta", "sets": ["Suite Two"]},
    ]
    assert [(s["name"], s["agent"]) for s in data["sets"]] == [
        ("Suite One", "alpha"),
        ("Suite Two", "beta"),
    ]


def test_title_is_optional_in_the_file_and_the_flag_overrides_it(
    tmp_path: Path, two: tuple[Path, Path]
) -> None:
    one, _ = two
    plain = config_file(tmp_path / "plain.json", [agent_entry("a", S=one)])
    r, out = dash(tmp_path, "--config", plain)
    assert r.returncode == 0, r.stderr
    titled = config_file(tmp_path / "titled.json", [agent_entry("a", S=one)], title="From file")
    out.unlink()
    r, out = dash(tmp_path, "--config", titled, "--title", "From flag")
    assert r.returncode == 0, r.stderr
    assert data_of(out)["title"] == "From flag"


def test_relative_dir_is_resolved_against_the_files_folder(tmp_path: Path) -> None:
    folder = tmp_path / "ws"
    mk(folder, "inside", same_runs(["a1"]))  # folder/sets/inside
    mk(tmp_path / "other", "sibling", same_runs(["b1"]))  # other/sets/sibling
    cfg = config_file(
        folder / "conf" / "ws.json",
        [
            {
                "name": "ag",
                "suites": [
                    {"name": "Down", "dir": "../sets/inside"},
                    {"name": "Across", "dir": "../../other/sets/sibling"},
                ],
            }
        ],
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    r, out = dash(tmp_path, "--config", cfg, cwd=elsewhere)
    assert r.returncode == 0, r.stderr
    runs = {s["name"]: [x["run_id"] for x in s["runs"]] for s in data_of(out)["sets"]}
    assert runs == {"Down": ["a1"], "Across": ["b1"]}


def test_config_suites_come_before_set_suites(tmp_path: Path, two: tuple[Path, Path]) -> None:
    one, other = two
    third = mk(tmp_path / "w", "three", same_runs(["c1"]))
    cfg = config_file(tmp_path / "ws.json", [agent_entry("alpha", File=one)])
    r, out = dash(
        tmp_path, "--set", f"beta/Flag={other}", "--config", cfg, "--set", f"Last={third}"
    )
    assert r.returncode == 0, r.stderr
    data = data_of(out)
    assert [s["name"] for s in data["sets"]] == ["File", "Flag", "Last"]
    assert data["agents"] == [
        {"name": "alpha", "sets": ["File"]},
        {"name": "beta", "sets": ["Flag"]},
        {"name": "Last", "sets": ["Last"]},
    ]


def test_a_set_name_clashing_with_the_file_exits_2(tmp_path: Path, two: tuple[Path, Path]) -> None:
    one, other = two
    cfg = config_file(tmp_path / "ws.json", [agent_entry("alpha", Same=one)])
    r, out = dash(tmp_path, "--config", cfg, "--set", f"Same={other}")
    assert r.returncode == 2
    assert not out.exists()


def test_neither_config_nor_set_exits_2(tmp_path: Path) -> None:
    r, out = dash(tmp_path)
    assert r.returncode == 2
    assert not out.exists()


def bad_configs(tmp_path: Path, good: Path) -> dict[str, Path]:
    base = {"schema": "triana-evals/1"}
    suite = {"name": "S", "dir": str(good)}
    shapes: dict[str, Any] = {
        "list": [],
        "no-agents": base,
        "agents-string": {**base, "agents": "x"},
        "agent-without-suites": {**base, "agents": [{"name": "a"}]},
        "agent-without-name": {**base, "agents": [{"suites": [suite]}]},
        "suite-without-dir": {**base, "agents": [{"name": "a", "suites": [{"name": "S"}]}]},
        "suite-without-name": {**base, "agents": [{"name": "a", "suites": [{"dir": str(good)}]}]},
        "name-not-text": {**base, "agents": [{"name": 5, "suites": [suite]}]},
        "empty-agent-name": {**base, "agents": [{"name": "", "suites": [suite]}]},
        "blank-agent-name": {**base, "agents": [{"name": "  ", "suites": [suite]}]},
        "empty-suite-name": {
            **base,
            "agents": [{"name": "a", "suites": [{"name": "", "dir": str(good)}]}],
        },
        "duplicate-in-agent": {
            **base,
            "agents": [{"name": "a", "suites": [suite, {"name": "S", "dir": str(good)}]}],
        },
        "duplicate-across-agents": {
            **base,
            "agents": [
                {"name": "a", "suites": [suite]},
                {"name": "b", "suites": [{"name": "S", "dir": str(good)}]},
            ],
        },
        "missing-directory": {
            **base,
            "agents": [{"name": "a", "suites": [{"name": "S", "dir": str(tmp_path / "nope")}]}],
        },
        "missing-relative-directory": {
            **base,
            "agents": [{"name": "a", "suites": [{"name": "S", "dir": "nope/nowhere"}]}],
        },
    }
    out = {name: write_json(tmp_path / f"{name}.json", body) for name, body in shapes.items()}
    notjson = tmp_path / "notjson.json"
    notjson.write_text("{not json", encoding="utf-8")
    out["not-json"] = notjson
    out["missing-file"] = tmp_path / "absent.json"
    return out


BAD_NAMES = [
    "list", "no-agents", "agents-string", "agent-without-suites", "agent-without-name",
    "suite-without-dir", "suite-without-name", "name-not-text", "empty-agent-name",
    "blank-agent-name", "empty-suite-name", "duplicate-in-agent", "duplicate-across-agents",
    "missing-directory", "missing-relative-directory", "not-json", "missing-file",
]  # fmt: skip


@pytest.mark.parametrize("name", BAD_NAMES)
def test_bad_workspace_file_exits_2_for_dashboard(
    tmp_path: Path, two: tuple[Path, Path], name: str
) -> None:
    files = bad_configs(tmp_path / "cfgs", two[0])
    r, out = dash(tmp_path, "--config", files[name])
    assert r.returncode == 2, name
    assert not out.exists()


@pytest.mark.parametrize("name", BAD_NAMES)
def test_bad_workspace_file_exits_2_for_app_before_serving(
    tmp_path: Path, two: tuple[Path, Path], name: str
) -> None:
    files = bad_configs(tmp_path / "cfgs", two[0])
    code, _ = app_exit("--config", files[name], "--port", "0", "--no-open")
    assert code == 2, name


# ------------------------------------------------------------ 16.2 app


def test_app_help_works() -> None:
    r = cli("app", "--help")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip()


def test_page_is_served_without_embedded_data(tmp_path: Path) -> None:
    one = mk(tmp_path, "zzsuiteone", same_runs(["zzrunone"]))
    with App("--set", one) as app:
        page = app.get("/")
        assert page.status == 200
        assert "text/html" in page.headers["Content-Type"]
        text = page.text
        for element in (
            "agent-picker",
            "set-picker",
            "nav-overview",
            "grid",
        ):
            assert text.count(f'id="{element}"') == 1, element
        data_element = re.search(
            r'<script[^>]*id="triana-evals-data"[^>]*>(.*?)</script>', text, re.DOTALL
        )
        assert data_element is None or data_element.group(1).strip() == ""
        assert "zzrunone" not in without_data_uris(text)
        assert "zzsuiteone" not in without_data_uris(text)
        assert "api/data" in text
        assert "http://" not in text and "https://" not in text


def test_api_data_matches_the_dashboard_object_and_is_not_cached(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", held_runs(["a1", "a2"]), held=True)
    shown = dashboard("--set", f"ag/One={one}", "--out", tmp_path / "d.html", "--json")
    assert shown.returncode == 0, shown.stderr
    with App("--set", f"ag/One={one}") as app:
        reply = app.get("/api/data")
        assert reply.status == 200
        assert "json" in reply.headers["Content-Type"]
        assert reply.headers["Cache-Control"] == "no-store"
        served = reply.json()
    expected = shown.json()
    assert set(served) == set(expected)
    served.pop("generated_at")
    expected.pop("generated_at")
    assert served == expected


@pytest.mark.parametrize("path", ["/nope", "/api", "/api/data/x", "/index.html", "/api/other"])
def test_unknown_paths_give_404(tmp_path: Path, path: str) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    with App("--set", one) as app:
        assert app.get(path).status == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
@pytest.mark.parametrize("path", ["/", "/api/data"])
def test_other_methods_give_405(tmp_path: Path, method: str, path: str) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    with App("--set", one) as app:
        reply = http(app.base + path, method=method, data=b"x=1")
        assert reply.status == 405


def test_data_is_live_without_restarting(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    with App("--set", one) as app:
        before = app.get("/api/data").json()["sets"][0]
        assert [r["run_id"] for r in before["runs"]] == ["a1"]
        assert before["baseline_run_id"] is None
        outcomes = {t: ["pass", "pass"] for t in ("t1", "t2", "t3", "t4")}
        planned_run(tmp_path / "stubs" / "one", one, "a2", outcomes, k=2)
        stamp(one, "a2", 9)
        marked = cli("baseline", "--set", one, "a1")
        assert marked.returncode == 0, marked.stderr
        after = app.get("/api/data").json()["sets"][0]
        assert [r["run_id"] for r in after["runs"]] == ["a1", "a2"]
        assert after["baseline_run_id"] == "a1"
        assert after["default_pair"] == {"run_a": "a1", "run_b": "a2"}


def test_serving_writes_nothing_to_the_suite(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", held_runs(["a1", "a2"]), held=True)
    cfg = config_file(tmp_path / "ws.json", [agent_entry("a", S=one)])
    files_before = snapshot(one)
    cfg_before = cfg.read_bytes()
    with App("--config", cfg) as app:
        app.get("/")
        app.get("/api/data")
        app.get("/missing")
        http(app.base + "/api/data", method="POST", data=b"{}")
    assert snapshot(one) == files_before
    assert cfg.read_bytes() == cfg_before


def test_server_binds_loopback_only(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # no packet is sent; this only picks the outgoing address
        lan = probe.getsockname()[0]
    except OSError:
        lan = ""
    finally:
        probe.close()
    with App("--set", one) as app:
        assert app.get("/api/data").status == 200
        if not lan or lan.startswith("127."):
            pytest.skip("this machine has no non-loopback address to probe")
        with pytest.raises(OSError), socket.create_connection((lan, app.port), timeout=5):
            pass


def test_port_in_use_exits_2(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        holder.bind(("127.0.0.1", 0))
        holder.listen(1)
        port = holder.getsockname()[1]
        code, _ = app_exit("--set", one, "--port", str(port), "--no-open")
    finally:
        holder.close()
    assert code == 2


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--port", "0", "--no-open"],
        ["--set", "{missing}", "--port", "0", "--no-open"],
        ["--set", "{one}", "--set", "{one}", "--port", "0", "--no-open"],
        ["--set", "=" + "{one}", "--port", "0", "--no-open"],
        ["--set", "/N={one}", "--port", "0", "--no-open"],
        ["--set", "{one}", "--port", "notanumber", "--no-open"],
        ["--config", "{missing}", "--port", "0", "--no-open"],
    ],
)
def test_bad_arguments_exit_2_before_any_server_starts(tmp_path: Path, args: list[str]) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    filled = [a.format(one=one, missing=tmp_path / "nope") for a in args]
    code, _ = app_exit(*filled)
    assert code == 2


def test_sigint_exits_0(tmp_path: Path) -> None:
    one = mk(tmp_path, "one", same_runs(["a1"]))
    with App("--set", one) as app:
        assert app.get("/api/data").status == 200
        assert interrupt(app) == 0


def test_app_follows_the_file_title_and_flag(tmp_path: Path, two: tuple[Path, Path]) -> None:
    one, other = two
    cfg = config_file(
        tmp_path / "ws.json",
        [agent_entry("alpha", A=one), agent_entry("beta", B=other)],
        title="File title",
    )
    with App("--config", cfg) as app:
        data = app.get("/api/data").json()
    assert data["title"] == "File title"
    assert data["agents"] == [{"name": "alpha", "sets": ["A"]}, {"name": "beta", "sets": ["B"]}]
    with App(
        "--config", cfg, "--title", "Flag title", "--set", f"gamma/C={one.parent / 'two'}"
    ) as app:
        data = app.get("/api/data").json()
    assert data["title"] == "Flag title"
    assert [s["name"] for s in data["sets"]] == ["A", "B", "C"]


# ------------------------------------------------------------ 16.3 coverage


def test_coverage_is_null_without_the_file(two: tuple[Path, Path], tmp_path: Path) -> None:
    r, out = dash(tmp_path, "--set", two[0], "--set", two[1])
    assert r.returncode == 0, r.stderr
    assert [s["coverage"] for s in data_of(out)["sets"]] == [None, None]


def test_coverage_counts(tmp_path: Path) -> None:
    suite = build_coverage_suite(tmp_path)
    coverage_file(suite, COVERAGE_CATEGORIES)
    r, out = dash(tmp_path, "--set", suite)
    assert r.returncode == 0, r.stderr
    assert data_of(out)["sets"][0]["coverage"] == EXPECTED_COVERAGE
    # the held-out task is counted (Legal) and never named
    assert "zzcovheld" not in without_data_uris(out.read_text(encoding="utf-8"))


def test_coverage_with_no_categories_is_zero_of_zero(tmp_path: Path) -> None:
    suite = build_coverage_suite(tmp_path)
    coverage_file(suite, [])
    r, out = dash(tmp_path, "--set", suite)
    assert r.returncode == 0, r.stderr
    assert data_of(out)["sets"][0]["coverage"] == {"covered": 0, "total": 0, "categories": []}


def test_coverage_is_served_live(tmp_path: Path) -> None:
    suite = build_coverage_suite(tmp_path)
    with App("--set", suite) as app:
        assert app.get("/api/data").json()["sets"][0]["coverage"] is None
        coverage_file(suite, COVERAGE_CATEGORIES)
        assert app.get("/api/data").json()["sets"][0]["coverage"] == EXPECTED_COVERAGE


BAD_COVERAGE: dict[str, Any] = {
    "list": [],
    "no-categories": {"schema": "triana-evals/1"},
    "categories-not-list": {"schema": "triana-evals/1", "categories": "x"},
    "category-without-name": {"schema": "triana-evals/1", "categories": [{"tags": ["a"]}]},
    "category-without-tags": {"schema": "triana-evals/1", "categories": [{"name": "A"}]},
    "tags-not-list": {"schema": "triana-evals/1", "categories": [{"name": "A", "tags": "a"}]},
    "tag-not-text": {"schema": "triana-evals/1", "categories": [{"name": "A", "tags": [3]}]},
}


@pytest.mark.parametrize("name", [*BAD_COVERAGE, "not-json"])
def test_invalid_coverage_file_exits_2_for_dashboard_and_app(tmp_path: Path, name: str) -> None:
    suite = build_coverage_suite(tmp_path)
    if name == "not-json":
        (suite / "coverage.json").write_text("{nope", encoding="utf-8")
    else:
        write_json(suite / "coverage.json", BAD_COVERAGE[name])
    r, out = dash(tmp_path, "--set", suite)
    assert r.returncode == 2
    assert not out.exists()
    code, _ = app_exit("--set", suite, "--port", "0", "--no-open")
    assert code == 2


# ------------------------------------------------------------ 16.4 page


PRESENT = [
    "agent-picker", "set-picker", "nav-overview", "nav-history", "nav-tasks", "nav-graders",
    "nav-runs", "overview", "history", "tasks", "graders", "runs", "eval-identity", "run-a",
    "run-b", "refresh", "verdict", "changes", "trust", "setup", "grid", "summary", "time",
]  # fmt: skip
ABSENT = ["details", "compare", "tab-runs", "tab-compare", "tab-tasks", "tab-time"]
MARKERS = ("ZQXCONV", "ZQXREPLY", "ZQXVALUE", "ZQXQUESTION", "ZQXJREASON", "ZQXERRDETAIL")


class Big:
    def __init__(self, text: str, served_page: str, served: str, embedded: dict[str, Any]) -> None:
        self.text = text
        self.served_page = served_page
        self.served = served
        self.embedded = embedded


@pytest.fixture(scope="module")
def big(tmp_path_factory: pytest.TempPathFactory) -> Big:
    dirs = build_sets(tmp_path_factory.mktemp("sets"), tmp_path_factory.mktemp("private"))
    args: list[str | Path] = []
    for name, directory in dirs.items():
        args += ["--set", f"{name}={directory}"]
    out = tmp_path_factory.mktemp("page") / "dash.html"
    r = dashboard(*args, "--out", out)
    assert r.returncode == 0, r.stderr
    with App(*args) as app:
        page = app.get("/").text
        served = app.get("/api/data").text
    return Big(out.read_text(encoding="utf-8"), page, served, data_of(out))


@pytest.mark.parametrize("element", PRESENT)
def test_every_app_id_exists_once(big: Big, element: str) -> None:
    assert big.text.count(f'id="{element}"') == 1, "file"
    assert big.served_page.count(f'id="{element}"') == 1, "served page"


@pytest.mark.parametrize("element", ABSENT)
def test_removed_ids_are_gone(big: Big, element: str) -> None:
    assert f'id="{element}"' not in big.text
    assert f'id="{element}"' not in big.served_page


def test_nav_items_are_buttons_or_links_not_panels(big: Big) -> None:
    for view in ("overview", "history", "tasks", "graders", "runs"):
        assert re.search(rf'<(button|a)\b[^>]*\bid="nav-{view}"', big.text), view
        assert re.search(rf'<(div|section|main)\b[^>]*\bid="{view}"', big.text), view


def test_file_is_still_self_contained(big: Big) -> None:
    for text in (big.text, big.served_page):
        assert "http://" not in text
        assert "https://" not in text
        assert not re.search(r"<script[^>]*\bsrc\s*=", text, re.IGNORECASE)
        assert not re.search(r"<link\b(?![^>]*\brel\s*=\s*[\"']?icon)", text, re.IGNORECASE)
    assert big.text.count('id="triana-evals-data"') == 1


def test_served_data_equals_the_embedded_data(big: Big) -> None:
    served = json.loads(big.served)
    embedded = dict(big.embedded)
    served.pop("generated_at")
    embedded.pop("generated_at")
    assert served == embedded


def test_privacy_and_held_out_rules_hold_for_the_file_and_the_api(big: Big) -> None:
    for page_text in (big.text, big.served_page, big.served):
        text = without_data_uris(page_text)
        assert HELD not in text
        assert HELD_TAG not in text
        for marker in MARKERS:
            assert marker not in text
        assert "zqxcmd" not in text.lower()


def visible_text(html: str) -> str:
    html = re.sub(r"<script\b.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<style\b.*?</style>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<[^>]+>", " ", html)


@pytest.mark.parametrize("which", ["text", "served_page"])
def test_wording_holds_on_the_static_text(big: Big, which: str) -> None:
    visible = visible_text(getattr(big, which)).lower()
    for phrase in ("set version", "split"):
        assert phrase not in visible
    for phrase in ("suite", "eval run", "grader"):
        assert phrase in visible
