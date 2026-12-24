"""`dashboard` (SPEC section 13.1): one self-contained HTML page over one or more eval sets.

The page holds its data once, as JSON, and an inline script draws every section from it. The data
names no held-out task and holds no conversation, reply, reason, question or command text.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from triana_evals import metrics, runner, store
from triana_evals.formats import SCHEMA, InputError, Task
from triana_evals.metrics import RunData

DEFAULT_TITLE: Final = "triana-evals dashboard"
GRID_SPLITS: Final = ("tune", "regression")


@dataclass(frozen=True)
class SetSource:
    name: str
    directory: Path


def parse_source(text: str) -> SetSource:
    """`DIR` or `NAME=DIR`. A `=` counts as the separator only when no path separator comes
    before it, so a directory whose own name holds `=` can still be given as a path."""
    name, sep, rest = text.partition("=")
    if sep and "/" not in name:
        if not name or not rest:
            raise InputError(f"--set {text!r}: expected DIR or NAME=DIR")
        return SetSource(name, Path(rest))
    if not text:
        raise InputError("--set must not be empty")
    path = Path(text)
    return SetSource(path.resolve().name, path)


def parse_sources(values: list[str]) -> list[SetSource]:
    """Every `--set` value, checked before anything is read: unique names, existing folders."""
    sources = [parse_source(value) for value in values]
    names = [source.name for source in sources]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise InputError(
            f"two sets have the display name {', '.join(map(repr, duplicates))}; "
            "give each a different NAME=DIR"
        )
    for source in sources:
        if not source.directory.is_dir():
            raise InputError(f"{source.directory}: no such set directory")
    return sources


def build_data(sources: list[SetSource], title: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "title": title,
        "generated_at": store.utc_now(),
        "sets": [set_data(source) for source in sources],
    }


def task_counts(tasks: list[Task]) -> dict[str, int]:
    """Active tasks by split; retired tasks are counted apart whatever their split."""
    counts = {"tune": 0, "held_out": 0, "regression": 0, "retired": 0}
    for task in tasks:
        counts["retired" if task.status == "retired" else task.split] += 1
    return counts


def set_data(source: SetSource) -> dict[str, Any]:
    tasks = store.load_tasks(source.directory)
    grid_ids = [t.id for t in tasks if t.status == "active" and t.split in GRID_SPLITS]
    runs = sorted(
        runner.load_runs(source.directory),
        key=lambda run: (run.manifest.started_at, run.manifest.run_id),
    )
    floors = store.load_noise_floor(source.directory).entries
    return {
        "name": source.name,
        "set_version": store.set_version(tasks),
        "tasks": task_counts(tasks),
        "noise_floor": [
            {
                "key": key,
                "value": entry.value,
                "method": entry.method,
                "run_a": entry.run_a,
                "run_b": entry.run_b,
            }
            for key, entry in sorted(floors.items())
        ],
        "runs": [run_data(run, set(grid_ids)) for run in runs],
        "grid": {
            "task_ids": grid_ids,
            "cells": {run.manifest.run_id: grid_cells(run, grid_ids) for run in runs},
        },
    }


def grid_cells(run: RunData, grid_ids: list[str]) -> dict[str, dict[str, int]]:
    """One cell per grid task that the run planned or has a row for."""
    present = metrics.run_task_ids(run) & set(grid_ids)
    return {
        tally.task_id: {"graded": tally.graded, "passed": tally.passed, "errors": tally.errors}
        for tally in metrics.tallies(run, present)
    }


def wall_seconds(started: str, ended: str | None) -> float | None:
    if ended is None:
        return None
    try:
        start, end = datetime.fromisoformat(started), datetime.fromisoformat(ended)
    except ValueError:
        return None
    return (end - start).total_seconds()


def run_data(run: RunData, shown_ids: set[str]) -> dict[str, Any]:
    """One run, counted over every split. `shown_ids` are the tasks that may be named."""
    manifest = run.manifest
    overall = metrics.block(run, metrics.run_task_ids(run))
    return {
        "run_id": manifest.run_id,
        "agent_label": manifest.agent_label,
        "status": manifest.status,
        "k": manifest.k,
        "set_version": manifest.set_version,
        "judge_identity": metrics.judge_identity(manifest),
        "rejudged_from": manifest.rejudged_from,
        "started_at": manifest.started_at,
        "ended_at": manifest.ended_at,
        "wall_seconds": wall_seconds(manifest.started_at, manifest.ended_at),
        "graded": overall["graded"],
        "passed": overall["passed"],
        "errors": overall["errors"],
        "pass_rate": overall["mean_pass_rate"],
        "interval": overall["wilson_trials"],
        "pass_at_k": overall["pass_at_k"],
        "pass_hat_k": overall["pass_hat_k"],
        "cost_usd_total": overall["guardrails"]["cost_usd_total"],
        "time": {
            **metrics.time_totals(run.trials),
            "slowest": metrics.slowest_tasks(run.trials, shown_ids),
        },
    }


def embedded_json(data: dict[str, Any]) -> str:
    """The data as JSON that is safe inside a script element: no `<`, and every `/` escaped so
    that no `</script>` and no URL scheme such as `https://` appears in the file."""
    text = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace("/", "\\/")


def page(data: dict[str, Any]) -> str:
    return PAGE.replace("@@DATA@@", embedded_json(data))


def write_page(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.write_atomic(path, page(data))


PAGE: Final = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>triana-evals dashboard</title>
<style>
:root {
  color-scheme: light dark;
  --bg: #ffffff; --panel: #f6f7f9; --text: #1d2125; --muted: #5d6670; --line: #d8dde3;
  --bar: #2f6fb3; --band: rgba(47, 111, 179, 0.28); --floor: #b3541e;
  --agent: #2f6fb3; --judge: #8a5cc2;
  --p0: #c8452c; --p1: #e58a4e; --p2: #e9c46a; --p3: #8fbf7f; --p4: #2e8b57;
  --err: #7a7f87; --cell-text: #111111;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #15181c; --panel: #1e2227; --text: #e4e7eb; --muted: #9aa4ae; --line: #343a42;
    --bar: #6aa5e6; --band: rgba(106, 165, 230, 0.30); --floor: #f0955a;
    --agent: #6aa5e6; --judge: #b896e8;
    --p0: #d9614a; --p1: #e99a63; --p2: #e9cc7d; --p3: #9fcf8f; --p4: #4cae78;
    --err: #8e949c; --cell-text: #111111;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; padding: 24px; background: var(--bg); color: var(--text);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
main { max-width: 1200px; margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 18px; margin: 32px 0 8px; border-bottom: 1px solid var(--line); padding-bottom: 4px; }
h3 { font-size: 15px; margin: 18px 0 6px; }
p.note, .muted { color: var(--muted); }
p.note { margin: 4px 0 12px; max-width: 80ch; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; margin: 4px 0 8px; }
th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid var(--line); vertical-align: middle; }
th { font-weight: 600; color: var(--muted); font-size: 12px; white-space: nowrap; }
td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
.track {
  position: relative; width: 220px; height: 16px; background: var(--panel);
  border: 1px solid var(--line); border-radius: 3px;
}
.track .fill { position: absolute; top: 0; bottom: 0; left: 0; background: var(--band); border-right: 3px solid var(--bar); }
.track .band { position: absolute; top: 6px; height: 4px; background: var(--text); }
.track .band::before, .track .band::after { content: ""; position: absolute; top: -4px; height: 12px; width: 2px; background: var(--text); }
.track .band::before { left: 0; } .track .band::after { right: 0; }
.ratetext { font-size: 12px; color: var(--muted); margin-top: 2px; font-variant-numeric: tabular-nums; }
.track .floor { position: absolute; top: -3px; bottom: -3px; border: 2px dashed var(--floor); border-radius: 2px; }
.stack { display: flex; width: 220px; height: 14px; background: var(--panel); border: 1px solid var(--line); border-radius: 3px; overflow: hidden; }
.stack .agent { background: var(--agent); }
.stack .judge { background: var(--judge); }
.key { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; margin: 6px 0 4px; color: var(--muted); font-size: 12px; }
.swatch { display: inline-block; width: 14px; height: 14px; border-radius: 2px; vertical-align: -3px; margin-right: 4px; border: 1px solid var(--line); }
.swatch.band { background: linear-gradient(var(--text), var(--text)) center / 100% 3px no-repeat; border-left: 2px solid var(--text); border-right: 2px solid var(--text); }
.swatch.floor { border: 2px dashed var(--floor); background: transparent; }
.cell {
  display: inline-flex; align-items: center; justify-content: center; width: 46px; height: 22px;
  border-radius: 3px; font-size: 11px; color: var(--cell-text); font-variant-numeric: tabular-nums;
  position: relative;
}
.p0 { background: var(--p0); } .p1 { background: var(--p1); } .p2 { background: var(--p2); }
.p3 { background: var(--p3); } .p4 { background: var(--p4); }
.err-only { background: repeating-linear-gradient(45deg, var(--err), var(--err) 4px, transparent 4px, transparent 8px); color: var(--text); border: 1px solid var(--err); }
.cell.has-err::after { content: "!"; position: absolute; top: -6px; right: -4px; width: 12px; height: 12px; border-radius: 6px; background: var(--err); color: #fff; font-size: 9px; line-height: 12px; text-align: center; }
.none { border: 1px dashed var(--line); color: var(--muted); }
td.gridcell { padding: 3px 4px; text-align: center; }
th.runhead { max-width: 96px; overflow: hidden; text-overflow: ellipsis; text-align: center; padding: 5px 4px; }
.empty { color: var(--muted); font-style: italic; }
</style>
</head>
<body>
<main>
<h1 id="page-title"></h1>
<p class="note" id="page-meta"></p>
<p class="note">Errors are unknown: they are never counted as a pass or a fail and sit outside
every denominator. Held-out tasks are counted in the totals but never named on this page.</p>
<section id="summary"><h2>Summary</h2>
<p class="note">One row per set, using its latest complete run.</p></section>
<section id="runs"><h2>Runs</h2>
<p class="note">Pass rate of graded trials over every split. The dark line with end marks is the
95% Wilson interval on trials (trials of one task are not independent, so the true interval is wider). The dashed box
is the stored noise floor for the run's set version and judge, drawn either side of the rate: a
change between two runs smaller than this is within noise.</p></section>
<section id="time"><h2>Where the time went</h2>
<p class="note">Agent time is the agent socket call; judge time is the judge calls made while
grading. Wall time is the run's end minus its start. Slowest tasks never include held-out or
retired tasks.</p></section>
<section id="grid"><h2>Task by run</h2>
<p class="note">Tune and regression tasks only. Each cell is one task in one run: passed of graded
trials, coloured by the pass fraction.</p></section>
</main>
<script type="application/json" id="triana-evals-data">@@DATA@@</script>
<script>
(function () {
  "use strict";
  var data = JSON.parse(document.getElementById("triana-evals-data").textContent);

  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      if (key === "text") { node.textContent = attrs[key]; }
      else if (key === "style") { node.setAttribute("style", attrs[key]); }
      else { node.setAttribute(key, attrs[key]); }
    });
    (children || []).forEach(function (child) {
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    });
    return node;
  }
  function isNum(x) { return typeof x === "number" && isFinite(x); }
  function pct(x) { return isNum(x) ? (x * 100).toFixed(1) + "%" : "n/a"; }
  function dec(x, digits) { return isNum(x) ? x.toFixed(digits) : "n/a"; }
  function secs(ms) { return isNum(ms) ? (ms / 1000).toFixed(1) + " s" : "n/a"; }
  function ofText(a, b) { return a + " of " + b; }
  function interval(iv) { return iv ? pct(iv[0]) + " to " + pct(iv[1]) : "n/a"; }
  function short(text) { return text ? text.replace("T", " ").replace("Z", " UTC") : "n/a"; }
  function table(headers, rows) {
    var head = el("tr", {}, headers.map(function (h) { return el("th", { text: h }); }));
    var body = rows.map(function (cells) {
      return el("tr", {}, cells.map(function (c) {
        if (c && c.nodeType) { return el("td", {}, [c]); }
        return el("td", { "class": "num", text: c === null || c === undefined ? "n/a" : String(c) });
      }));
    });
    return el("div", { "class": "scroll" }, [el("table", {}, [el("thead", {}, [head]), el("tbody", {}, body)])]);
  }
  function empty(text) { return el("p", { "class": "empty", text: text }); }
  function latestComplete(set) {
    var done = set.runs.filter(function (r) { return r.status === "complete"; });
    return done.length ? done[done.length - 1] : null;
  }
  function floorFor(set, run) {
    var key = run.judge_identity ? run.set_version + ":" + run.judge_identity : run.set_version;
    var found = set.noise_floor.filter(function (f) { return f.key === key && f.method; });
    return found.length ? found[0] : null;
  }
  function clamp(x) { return Math.max(0, Math.min(1, x)); }
  function rateBar(run, floor) {
    var track = el("div", { "class": "track", title: "pass rate " + pct(run.pass_rate) +
      ", 95% interval " + interval(run.interval) + (floor ? ", noise floor \\u00b1" + dec(floor.value, 3) : "") });
    if (!isNum(run.pass_rate)) { return el("span", { "class": "muted", text: "no graded trials" }); }
    var box = el("div", {}, [track, el("div", { "class": "ratetext", text: pct(run.pass_rate) + " (95% interval " + interval(run.interval) + ")" })]);
    track.appendChild(el("div", { "class": "fill", style: "width:" + (run.pass_rate * 100) + "%" }));
    if (run.interval) {
      var lo = clamp(run.interval[0]), hi = clamp(run.interval[1]);
      track.appendChild(el("div", { "class": "band", style: "left:" + lo * 100 + "%;width:" + (hi - lo) * 100 + "%" }));
    }
    if (floor) {
      var flo = clamp(run.pass_rate - floor.value), fhi = clamp(run.pass_rate + floor.value);
      track.appendChild(el("div", { "class": "floor", style: "left:" + flo * 100 + "%;width:" + (fhi - flo) * 100 + "%" }));
    }
    return box;
  }
  function judgeText(run) { return run.judge_identity ? run.judge_identity : "none"; }
  function agentCount(t) {
    return isNum(t.agent_ms_total) && isNum(t.agent_ms_mean) && t.agent_ms_mean > 0
      ? Math.round(t.agent_ms_total / t.agent_ms_mean) : 0;
  }

  document.title = data.title;
  document.getElementById("page-title").textContent = data.title;
  var runCount = data.sets.reduce(function (n, s) { return n + s.runs.length; }, 0);
  document.getElementById("page-meta").textContent = "Generated " + short(data.generated_at) +
    " from " + data.sets.length + " set(s) and " + runCount + " run(s).";

  // Summary
  var summary = document.getElementById("summary");
  summary.appendChild(table(
    ["Set", "Set version", "Tasks (tune / regression / held out / retired)", "Runs",
     "Latest complete run", "Agent label", "Passed of graded", "Pass rate", "95% interval", "Errors"],
    data.sets.map(function (set) {
      var t = set.tasks, run = latestComplete(set);
      var tasks = t.tune + " / " + t.regression + " / " + t.held_out + " / " + t.retired;
      if (!run) {
        return [set.name, el("code", { text: set.set_version }), tasks, set.runs.length,
                "no complete run", "", "", "", "", ""];
      }
      return [set.name, el("code", { text: set.set_version }), tasks, set.runs.length, run.run_id,
              run.agent_label, ofText(run.passed, run.graded), pct(run.pass_rate),
              interval(run.interval), run.errors];
    })
  ));

  // Runs
  var runsSection = document.getElementById("runs");
  runsSection.appendChild(el("div", { "class": "key" }, [
    el("span", {}, [el("span", { "class": "swatch", style: "background:var(--band);border-right:3px solid var(--bar)" }), "pass rate"]),
    el("span", {}, [el("span", { "class": "swatch band" }), "95% interval"]),
    el("span", {}, [el("span", { "class": "swatch floor" }), "noise floor either side of the rate"])
  ]));
  data.sets.forEach(function (set) {
    runsSection.appendChild(el("h3", { text: set.name }));
    if (!set.runs.length) { runsSection.appendChild(empty("No runs yet.")); }
    else {
      runsSection.appendChild(table(
        ["Run", "Agent label", "Started", "k", "Judge", "Passed of graded", "Pass rate and interval",
         "Noise floor", "pass@k", "pass^k", "Errors", "Cost (USD)"],
        set.runs.map(function (run) {
          var floor = floorFor(set, run);
          var name = run.run_id + (run.status !== "complete" ? " (" + run.status + ")" : "") +
            (run.rejudged_from ? " (rejudged from " + run.rejudged_from + ")" : "") +
            (run.set_version !== set.set_version ? " (older set version)" : "");
          return [name, run.agent_label, short(run.started_at), run.k,
                  el("code", { text: judgeText(run) }), ofText(run.passed, run.graded),
                  rateBar(run, floor), floor ? "\\u00b1" + dec(floor.value, 3) : "none saved", dec(run.pass_at_k, 3),
                  dec(run.pass_hat_k, 3), run.errors, dec(run.cost_usd_total, 4)];
        })
      ));
    }
    if (set.noise_floor.length) {
      runsSection.appendChild(el("p", { "class": "note", text: "Stored noise floors of this set:" }));
      runsSection.appendChild(table(["Key (set version : judge)", "Value", "Method", "Runs"],
        set.noise_floor.map(function (f) {
          return [el("code", { text: f.key }), dec(f.value, 3),
                  f.method || "old method (not used)", f.run_a + " and " + f.run_b];
        })));
    }
  });

  // Time
  var timeSection = document.getElementById("time");
  timeSection.appendChild(el("div", { "class": "key" }, [
    el("span", {}, [el("span", { "class": "swatch", style: "background:var(--agent)" }), "agent time"]),
    el("span", {}, [el("span", { "class": "swatch", style: "background:var(--judge)" }), "judge time"]),
    el("span", { text: "bars share one scale within a set" })
  ]));
  data.sets.forEach(function (set) {
    timeSection.appendChild(el("h3", { text: set.name }));
    if (!set.runs.length) { timeSection.appendChild(empty("No runs yet.")); return; }
    var most = set.runs.reduce(function (m, r) {
      return Math.max(m, (r.time.agent_ms_total || 0) + (r.time.judge_ms_total || 0));
    }, 0);
    timeSection.appendChild(table(
      ["Run", "Wall time", "Agent total", "Agent median", "Agent max", "Agent reported",
       "Judge total", "Judge reported", "Agent and judge", "Slowest tasks (mean agent time)"],
      set.runs.map(function (run) {
        var t = run.time, a = t.agent_ms_total || 0, j = t.judge_ms_total || 0;
        var stack = el("div", { "class": "stack", title: "agent " + secs(t.agent_ms_total) + ", judge " + secs(t.judge_ms_total) }, most > 0 ? [
          el("div", { "class": "agent", style: "width:" + (a / most * 100) + "%" }),
          el("div", { "class": "judge", style: "width:" + (j / most * 100) + "%" })
        ] : []);
        var slow = t.slowest.length
          ? el("span", { text: t.slowest.map(function (s) { return s.task_id + " " + secs(s.agent_ms_mean); }).join(", ") })
          : el("span", { "class": "muted", text: "none reported" });
        return [run.run_id, isNum(run.wall_seconds) ? run.wall_seconds.toFixed(1) + " s" : "n/a",
                secs(t.agent_ms_total), secs(t.agent_ms_median), secs(t.agent_ms_max),
                ofText(agentCount(t), run.graded) + " trials", secs(t.judge_ms_total),
                ofText(t.judge_reported || 0, run.graded) + " trials", stack, slow];
      })
    ));
  });

  // Grid
  var gridSection = document.getElementById("grid");
  var bins = [["p0", "0%"], ["p1", "under 40%"], ["p2", "40% to under 70%"], ["p3", "70% to under 100%"], ["p4", "100%"]];
  gridSection.appendChild(el("div", { "class": "key" }, bins.map(function (b) {
    return el("span", {}, [el("span", { "class": "swatch " + b[0] }), b[1]]);
  }).concat([
    el("span", {}, [el("span", { "class": "swatch err-only" }), "errors only (unknown)"]),
    el("span", {}, [el("span", { "class": "swatch", style: "background:var(--err);border-radius:7px" }), "! some trials errored"]),
    el("span", {}, [el("span", { "class": "swatch none" }), "not in this run"])
  ])));
  function binOf(frac) {
    if (frac <= 0) { return "p0"; }
    if (frac < 0.4) { return "p1"; }
    if (frac < 0.7) { return "p2"; }
    if (frac < 1) { return "p3"; }
    return "p4";
  }
  function gridCell(taskId, run, cell) {
    if (!cell) { return el("span", { "class": "cell none", title: taskId + " was not in run " + run.run_id, text: "-" }); }
    var tip = taskId + " in " + run.run_id + ": " + ofText(cell.passed, cell.graded) +
      " graded trials passed, " + cell.errors + " error(s) (unknown, not counted)";
    if (cell.graded === 0) { return el("span", { "class": "cell err-only", title: tip, text: "err" }); }
    var cls = "cell " + binOf(cell.passed / cell.graded) + (cell.errors ? " has-err" : "");
    return el("span", { "class": cls, title: tip, text: cell.passed + "/" + cell.graded });
  }
  data.sets.forEach(function (set) {
    gridSection.appendChild(el("h3", { text: set.name }));
    if (!set.grid.task_ids.length) { gridSection.appendChild(empty("No tune or regression tasks.")); return; }
    if (!set.runs.length) { gridSection.appendChild(empty("No runs yet.")); return; }
    var head = el("tr", {}, [el("th", { text: "Task" })].concat(set.runs.map(function (run) {
      return el("th", { "class": "runhead", title: run.run_id + " (" + run.agent_label + ")", text: run.run_id });
    })));
    var rows = set.grid.task_ids.map(function (taskId) {
      return el("tr", {}, [el("td", {}, [el("code", { text: taskId })])].concat(set.runs.map(function (run) {
        var cells = set.grid.cells[run.run_id] || {};
        return el("td", { "class": "gridcell" }, [gridCell(taskId, run, cells[taskId])]);
      })));
    });
    gridSection.appendChild(el("div", { "class": "scroll" }, [
      el("table", { style: "width:auto" }, [el("thead", {}, [head]), el("tbody", {}, rows)])
    ]));
  });
})();
</script>
</body>
</html>
"""
