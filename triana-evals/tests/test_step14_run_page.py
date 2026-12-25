"""Step 14 acceptance tests: the run list, the run page and the task side panel (SPEC section 18).

Section 18 changes the page only, so these are static checks of the page file, as served by `app`
at `/` and as written by `dashboard`. The markup is read with the standard-library HTML parser
(script and style content is not markup, so an id written only inside a script string does not
count). No browser is used.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

import pytest
from conftest import cli
from step12_support import App
from step13_support import SUITE, Drill, build_drill, run_path, trial_path

VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr",
}  # fmt: skip
NEW_IDS = ["run-page", "run-back", "run-metrics", "task-panel", "task-panel-close", "trial-back"]
KEPT_IDS = [
    "run-detail", "run-tasks", "run-tasks-filter", "trial-detail", "trial-task",
    "trial-transcript", "trial-graders", "trial-picker", "trial-other", "drill-unavailable",
    "summary", "time", "run-graders",
]  # fmt: skip
INSIDE = [
    ("time", "run-metrics"),
    ("run-metrics", "run-page"),
    ("run-tasks", "run-page"),
    ("run-tasks-filter", "run-page"),
    ("run-graders", "run-page"),
    ("run-detail", "run-page"),
    ("run-back", "run-page"),
    ("task-panel", "run-page"),
    ("trial-detail", "task-panel"),
    ("task-panel-close", "task-panel"),
    ("trial-picker", "trial-detail"),
    ("trial-other", "trial-detail"),
    ("trial-back", "trial-detail"),
    ("trial-graders", "trial-detail"),
    ("trial-transcript", "trial-detail"),
    ("trial-task", "trial-detail"),
    ("summary", "runs"),
]  # fmt: skip
NOT_INSIDE = [("summary", "run-page"), ("run-page", "runs"), ("time", "runs")]


class Markup(HTMLParser):
    """Every element with an id: how often it appears, its ancestors' ids, document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str | None]] = []
        self.count: dict[str, int] = {}
        self.ancestors: dict[str, list[str]] = {}
        self.order: dict[str, int] = {}
        self.scripts: list[str] = []
        self._script: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = dict(attrs).get("id")
        if found is not None:
            self.count[found] = self.count.get(found, 0) + 1
            self.ancestors.setdefault(found, [i for _, i in self.stack if i])
            self.order.setdefault(found, len(self.order))
        if tag == "script" and dict(attrs).get("type") != "application/json":
            self._script = []
        if tag not in VOID:
            self.stack.append((tag, found))

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            self.scripts.append("".join(self._script))
            self._script = None
        for at in range(len(self.stack) - 1, -1, -1):
            if self.stack[at][0] == tag:
                del self.stack[at:]
                return

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script.append(data)


def parse(text: str) -> Markup:
    parser = Markup()
    parser.feed(text)
    parser.close()
    return parser


@pytest.fixture(scope="module")
def drill(tmp_path_factory: pytest.TempPathFactory) -> Drill:
    return build_drill(tmp_path_factory.mktemp("drill14"))


@pytest.fixture(scope="module")
def app(drill: Drill) -> Any:
    with App(*drill.set_args()) as running:
        yield running


@pytest.fixture(scope="module", params=["served", "file"])
def page(request: pytest.FixtureRequest, drill: Drill, app: App) -> tuple[str, Markup]:
    if request.param == "served":
        text = app.get("/").text
    else:
        out = drill.base / "page14.html"
        r = cli("dashboard", *drill.set_args(), "--out", out)
        assert r.returncode == 0, r.stderr
        text = out.read_text(encoding="utf-8")
    return text, parse(text)


# ------------------------------------------------------------ ids


@pytest.mark.parametrize("name", NEW_IDS)
def test_new_ids_are_static_markup_exactly_once(page: tuple[str, Markup], name: str) -> None:
    assert page[1].count.get(name) == 1


@pytest.mark.parametrize("name", KEPT_IDS)
def test_kept_ids_are_static_markup_exactly_once(page: tuple[str, Markup], name: str) -> None:
    assert page[1].count.get(name) == 1


@pytest.mark.parametrize("name", [*NEW_IDS, *KEPT_IDS])
def test_ids_are_written_as_the_literal_attribute(page: tuple[str, Markup], name: str) -> None:
    assert f'id="{name}"' in page[0]


# ------------------------------------------------------------ structure


@pytest.mark.parametrize(("inner", "outer"), INSIDE)
def test_element_is_inside_its_parent_element(
    page: tuple[str, Markup], inner: str, outer: str
) -> None:
    assert outer in page[1].ancestors[inner]


@pytest.mark.parametrize(("inner", "outer"), NOT_INSIDE)
def test_element_is_not_inside_the_other(page: tuple[str, Markup], inner: str, outer: str) -> None:
    assert outer not in page[1].ancestors[inner]


def test_run_page_is_not_nested_in_the_task_panel_or_the_other_way_round(
    page: tuple[str, Markup],
) -> None:
    found = page[1].ancestors
    assert "task-panel" not in found["run-page"]
    assert "run-page" in found["task-panel"]


def test_trial_parts_come_in_order_graders_transcript_task(page: tuple[str, Markup]) -> None:
    order = page[1].order
    assert order["trial-graders"] < order["trial-transcript"] < order["trial-task"]


def test_the_trial_list_comes_before_the_open_trial_parts(page: tuple[str, Markup]) -> None:
    order = page[1].order
    assert order["trial-picker"] < order["trial-graders"]
    assert order["trial-back"] < order["trial-graders"]


def test_the_runs_panel_holds_the_run_table_and_nothing_else_with_an_id_below_it(
    page: tuple[str, Markup],
) -> None:
    found = page[1].ancestors
    below = [i for i, chain in found.items() if "runs" in chain]
    assert "summary" in below
    for gone in ("run-detail", "run-tasks", "run-tasks-filter", "trial-detail", "time"):
        assert gone not in below, gone


# ------------------------------------------------------------ script and kept rules


def script_of(page: tuple[str, Markup]) -> str:
    return "\n".join(page[1].scripts)


def test_the_script_uses_history_entries_popstate_and_escape(page: tuple[str, Markup]) -> None:
    script = script_of(page)
    assert "pushState" in script
    assert "popstate" in script
    assert "keydown" in script
    assert "Escape" in script


def test_the_page_names_both_routes_and_the_hash_keys(page: tuple[str, Markup]) -> None:
    text = page[0]
    assert "api/run" in text
    assert "api/trial" in text
    script = script_of(page)
    for key in ("run", "task", "trial"):
        assert re.search(rf"""["']{key}["']""", script), key


def test_fetched_text_is_never_put_on_the_page_as_markup(page: tuple[str, Markup]) -> None:
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in page[0], sink


def test_the_page_is_still_self_contained(page: tuple[str, Markup]) -> None:
    text = page[0]
    assert "http://" not in text
    assert "https://" not in text
    assert not re.search(r"<script[^>]*\bsrc\s*=", text, re.IGNORECASE)
    assert not re.search(r"<link\b(?![^>]*\brel\s*=\s*[\"']?icon)", text, re.IGNORECASE)


def visible_text(html: str) -> str:
    html = re.sub(r"<script\b.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<style\b.*?</style>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<[^>]+>", " ", html)


def test_wording_holds_on_the_static_text(page: tuple[str, Markup]) -> None:
    visible = visible_text(page[0]).lower()
    for phrase in ("set version", "split"):
        assert phrase not in visible
    for phrase in ("suite", "eval run", "grader"):
        assert phrase in visible


def test_the_slowest_tasks_list_of_earlier_steps_is_gone(page: tuple[str, Markup]) -> None:
    assert "Slowest tasks" not in page[0]


# ------------------------------------------------------------ routes and data are unchanged


def test_routes_still_answer_on_the_step_13_fixture(app: App) -> None:
    assert app.get("/api/data").status == 200
    assert app.get(run_path("jr")).status == 200
    assert app.get(trial_path("jr", "ta", 0)).status == 200
    assert app.get("/api/data").json()["sets"][0]["name"] == SUITE


def test_the_served_page_still_has_no_embedded_data(app: App) -> None:
    text = app.get("/").text
    found = re.search(r'<script[^>]*id="triana-evals-data"[^>]*>(.*?)</script>', text, re.DOTALL)
    assert found is None or found.group(1).strip() == ""
