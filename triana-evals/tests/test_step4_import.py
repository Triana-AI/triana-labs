"""Step 4 acceptance tests: `import` and the personal-data scrub (SPEC sections 4, 6, 8, 10)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import SCHEMA, cli, files_under, write_json, write_jsonl


def do_import(adapter: str, src: Path, out: Path, *extra: str, cwd: Path | None = None):
    return cli("import", "--adapter", adapter, "--in", src, "--out", out, *extra, cwd=cwd)


def load_traces(out: Path) -> dict[str, dict[str, Any]]:
    """Trace files by id; also checks the file name is `<id>.json`."""
    traces: dict[str, dict[str, Any]] = {}
    for p in sorted(out.glob("*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        assert p.name == f"{t['id']}.json"
        traces[t["id"]] = t
    return traces


def clean(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop an absent-or-null optional `time` so message comparison is exact otherwise."""
    out = []
    for m in messages:
        m = dict(m)
        if m.get("time") is None:
            m.pop("time", None)
        out.append(m)
    return out


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    d = tmp_path / "traces"
    d.mkdir()
    return d


# ------------------------------------------------------------ chat-jsonl: happy path


def test_chat_jsonl_one_trace_per_conversation(tmp_path: Path, out_dir: Path) -> None:
    src = write_jsonl(
        tmp_path / "chats.jsonl",
        [
            {
                "id": "conv-a",
                "messages": [
                    {"role": "system", "content": "Be kind."},
                    {"role": "user", "content": "Where is my order?"},
                    {
                        "role": "assistant",
                        "text": "Let me look.",
                        "tool_calls": [
                            {
                                "name": "lookup_order",
                                "arguments": {"order_id": "A1", "opts": {"deep": True, "n": 2}},
                                "result": {"status": "late", "days": 3},
                            }
                        ],
                    },
                    {"role": "tool", "content": "raw tool output"},
                    {"role": "assistant", "content": "It is late, sorry."},
                ],
                "meta": {"channel": "web", "score": 0.5},
            },
            {"id": "conv-b", "messages": [{"role": "user", "content": "Hi"}]},
        ],
    )
    r = do_import("chat-jsonl", src, out_dir)
    assert r.returncode == 0, r.stderr
    traces = load_traces(out_dir)
    assert set(traces) == {"conv-a", "conv-b"}
    assert files_under(out_dir) == ["conv-a.json", "conv-b.json"]

    a = traces["conv-a"]
    assert a["schema"] == SCHEMA
    assert a["scrubbed"] is True
    assert isinstance(a["source"], str)
    assert "chat-jsonl" in a["source"]
    assert a["meta"] == {"channel": "web", "score": 0.5}
    assert clean(a["messages"]) == [
        {"role": "system", "text": "Be kind.", "tool_calls": []},
        {"role": "user", "text": "Where is my order?", "tool_calls": []},
        {
            "role": "assistant",
            "text": "Let me look.",
            "tool_calls": [
                {
                    "name": "lookup_order",
                    "arguments": {"order_id": "A1", "opts": {"deep": True, "n": 2}},
                    "result": {"status": "late", "days": 3},
                }
            ],
        },
        {"role": "tool", "text": "raw tool output", "tool_calls": []},
        {"role": "assistant", "text": "It is late, sorry.", "tool_calls": []},
    ]
    b = traces["conv-b"]
    assert clean(b["messages"]) == [{"role": "user", "text": "Hi", "tool_calls": []}]
    assert set(b) - {"meta"} == {"schema", "id", "messages", "source", "scrubbed"}


def test_trace_file_is_written_with_sorted_keys_and_one_trailing_newline(
    tmp_path: Path, out_dir: Path
) -> None:
    src = write_jsonl(
        tmp_path / "c.jsonl",
        [
            {
                "id": "x",
                "messages": [{"role": "user", "content": "héllo ✓"}],
                "meta": {"z": 1, "a": 2},
            }
        ],
    )
    assert do_import("chat-jsonl", src, out_dir).returncode == 0
    raw = (out_dir / "x.json").read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert not raw.endswith("\n\n")
    key_orders: list[list[str]] = []

    def record(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        key_orders.append([k for k, _ in pairs])
        return dict(pairs)

    json.loads(raw, object_pairs_hook=record)
    assert all(keys == sorted(keys) for keys in key_orders)
    assert "héllo ✓" in json.loads(raw)["messages"][0]["text"]


def test_missing_id_becomes_line_n(tmp_path: Path, out_dir: Path) -> None:
    src = write_jsonl(
        tmp_path / "c.jsonl",
        [
            {"messages": [{"role": "user", "content": "one"}]},
            {"messages": [{"role": "user", "content": "two"}]},
            {"id": "named", "messages": [{"role": "user", "content": "three"}]},
        ],
    )
    assert do_import("chat-jsonl", src, out_dir).returncode == 0
    traces = load_traces(out_dir)
    assert "named" in traces
    generated = sorted(i for i in traces if i != "named")
    assert len(generated) == 2
    assert all(re.fullmatch(r"line-\d+", i) for i in generated)
    texts = {i: traces[i]["messages"][0]["text"] for i in generated}
    assert sorted(texts.values()) == ["one", "two"]


def test_json_output_is_one_object(tmp_path: Path, out_dir: Path) -> None:
    src = write_jsonl(
        tmp_path / "c.jsonl", [{"id": "a", "messages": [{"role": "user", "content": "x"}]}]
    )
    r = do_import("chat-jsonl", src, out_dir, "--json")
    assert r.returncode == 0, r.stderr
    assert isinstance(r.json(), dict)
    assert files_under(out_dir) == ["a.json"]


def test_import_needs_no_set_and_creates_nothing_else(tmp_path: Path, out_dir: Path) -> None:
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    src = write_jsonl(
        tmp_path / "c.jsonl", [{"id": "a", "messages": [{"role": "user", "content": "x"}]}]
    )
    r = do_import("chat-jsonl", src, out_dir, cwd=cwd)
    assert r.returncode == 0, r.stderr
    assert files_under(cwd) == []
    assert files_under(out_dir) == ["a.json"]


# ------------------------------------------------------------ chat-jsonl: bad input


def test_bad_json_line_stops_import_and_writes_nothing(tmp_path: Path, out_dir: Path) -> None:
    good = {"id": "ok", "messages": [{"role": "user", "content": "x"}]}
    src = write_jsonl(tmp_path / "c.jsonl", [good, "{this is not json", good | {"id": "ok2"}])
    r = do_import("chat-jsonl", src, out_dir)
    assert r.returncode == 2
    assert "2" in r.stderr  # names the line (line 2 is the bad one)
    assert files_under(out_dir) == []


@pytest.mark.parametrize(
    "bad_row",
    [
        [1, 2, 3],
        {"id": "bad"},
        {"id": "bad", "messages": "hello"},
        {"id": "bad", "messages": [{"role": "robot", "content": "x"}]},
        {"id": "bad", "messages": [{"role": "user", "content": 5}]},
        {"id": "bad", "messages": ["just a string"]},
    ],
)
def test_wrong_shape_exits_2_and_writes_nothing(
    tmp_path: Path, out_dir: Path, bad_row: Any
) -> None:
    good = {"id": "ok", "messages": [{"role": "user", "content": "x"}]}
    src = write_jsonl(tmp_path / "c.jsonl", [good, bad_row])
    r = do_import("chat-jsonl", src, out_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert files_under(out_dir) == []


def test_unknown_adapter_exits_2_and_writes_nothing(tmp_path: Path, out_dir: Path) -> None:
    src = write_jsonl(
        tmp_path / "c.jsonl", [{"id": "a", "messages": [{"role": "user", "content": "x"}]}]
    )
    r = do_import("langfuse", src, out_dir)
    assert r.returncode == 2
    assert files_under(out_dir) == []


def test_missing_input_exits_2_and_writes_nothing(tmp_path: Path, out_dir: Path) -> None:
    r = do_import("chat-jsonl", tmp_path / "nope.jsonl", out_dir)
    assert r.returncode == 2
    assert files_under(out_dir) == []


# ------------------------------------------------------------ scrub


def import_one(tmp_path: Path, out_dir: Path, row: dict[str, Any], *extra: str) -> dict[str, Any]:
    src = write_jsonl(tmp_path / "c.jsonl", [row])
    r = do_import("chat-jsonl", src, out_dir, *extra)
    assert r.returncode == 0, r.stderr
    traces = load_traces(out_dir)
    assert len(traces) == 1
    return next(iter(traces.values()))


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("Mail me at ann.lee@example.com please", "Mail me at [email] please"),
        ("Plus form bob+news@mail.example.co.uk ok", "Plus form [email] ok"),
        ("Two: a@b.io and c_d@e-f.org end", "Two: [email] and [email] end"),
        ("Call +1 (415) 555-0123 now", "Call [phone] now"),
        ("Call (415) 555-0123 now", "Call [phone] now"),
        ("Call 415-555-0123 now", "Call [phone] now"),
        ("Call 415.555.0123 now", "Call [phone] now"),
        ("Call 415 555 0123 now", "Call [phone] now"),
        ("Call +442079460958 now", "Call [phone] now"),
        ("Call +14155550100 now", "Call [phone] now"),
        ("Call +1 415 555 0100 now", "Call [phone] now"),
        ("Call +44 (20) 7946-0958 now", "Call [phone] now"),
        ("Call 98765 43 210 now", "Call [phone] now"),
        ("Call (415)555-0100 now", "Call [phone] now"),
        ("Order #W2378156 ships to 415-555-0100", "Order #W2378156 ships to [phone]"),
        ("415-555-0100 or #W2378156, ask 2026-12-24", "[phone] or #W2378156, ask 2026-12-24"),
        ("Write x@y.com or ring 020 7946 0958 today", "Write [email] or ring [phone] today"),
    ],
)
def test_scrub_message_text_every_role(
    tmp_path: Path, out_dir: Path, original: str, expected: str
) -> None:
    roles = ["system", "user", "assistant", "tool"]
    row = {"id": "s", "messages": [{"role": ro, "content": original} for ro in roles]}
    t = import_one(tmp_path, out_dir, row)
    assert t["scrubbed"] is True
    assert [m["text"] for m in t["messages"]] == [expected] * 4
    assert original not in json.dumps(t)


@pytest.mark.parametrize(
    "text",
    [
        "Plain text with no personal data.",
        "order 12345 total 1,234 and ref 123456",
        "I am free 9 to 5 on 2 days, room 3.14",
        "unicode ✓ café\ttab\nnew line\n  spaces  at the end  ",
        "",
        "email-like words: at the rate, dot com, [email] and [phone] literal",
        "bare 7 digits 1234567 stay",
        "bare 10 digits 4155550100 stay",
        "bare 13 digits 1234567890123 stay",
        "date 2026-12-24 stays",
        "decimal 12.345678901234 stays",
        "two groups 99999 99999 stay",
        "two groups 555-0123 stay",
        "order #W2378156 stays",
        "id item_4155550100 stays",
        "glued abc415-555-0100 stays",
    ],
)
def test_text_without_personal_data_is_byte_identical(
    tmp_path: Path, out_dir: Path, text: str
) -> None:
    row = {"id": "s", "messages": [{"role": "user", "content": text}]}
    t = import_one(tmp_path, out_dir, row)
    assert t["messages"][0]["text"] == text
    assert t["scrubbed"] is True


def test_scrub_covers_tool_call_arguments_and_results(tmp_path: Path, out_dir: Path) -> None:
    call = {
        "name": "send",
        "arguments": {
            "to": "ann@example.com",
            "nested": {"phones": ["+1 415 555 0123", "no data here"], "n": 4155550123},
            "flag": True,
            "also": "ring 415.555.0123 today",
        },
        "result": {
            "note": "reach me on 415-555-0123",
            "rows": [{"mail": "z@z.org"}, "z@z.org"],
            "count": 3,
            "none": None,
        },
    }
    row = {"id": "s", "messages": [{"role": "assistant", "content": "ok", "tool_calls": [call]}]}
    t = import_one(tmp_path, out_dir, row)
    got = t["messages"][0]["tool_calls"][0]
    assert got["name"] == "send"
    assert got["arguments"] == {
        "to": "[email]",
        "nested": {"phones": ["[phone]", "no data here"], "n": 4155550123},
        "flag": True,
        "also": "ring [phone] today",
    }
    assert got["result"] == {
        "note": "reach me on [phone]",
        "rows": [{"mail": "[email]"}, "[email]"],
        "count": 3,
        "none": None,
    }
    blob = json.dumps(t)
    assert "ann@example.com" not in blob
    assert "555 0123" not in blob
    assert "555-0123" not in blob


KEEP_IN_TOOLS = [
    "4155550100",
    "1234567",
    "1234567890123",
    "2026-12-24",
    "12.345678901234",
    "99999 99999",
    "#W2378156",
    "item_4155550100",
    "abc415-555-0100",
]


def test_non_phone_values_in_tool_calls_are_unchanged(tmp_path: Path, out_dir: Path) -> None:
    call = {
        "name": "lookup",
        "arguments": {"ids": list(KEEP_IN_TOOLS), "sentence": "see #W2378156 and 4155550100"},
        "result": {"ids": list(KEEP_IN_TOOLS), "note": "order #W2378156 on 2026-12-24"},
    }
    row = {"id": "s", "messages": [{"role": "assistant", "content": "ok", "tool_calls": [call]}]}
    t = import_one(tmp_path, out_dir, row)
    got = t["messages"][0]["tool_calls"][0]
    assert got["arguments"] == call["arguments"]
    assert got["result"] == call["result"]


def test_phone_next_to_order_id_in_tool_call_only_phone_replaced(
    tmp_path: Path, out_dir: Path
) -> None:
    call = {
        "name": "update",
        "arguments": {"note": "order #W2378156 call +14155550100", "id": "#W2378156"},
        "result": "item_4155550100 for 415-555-0100",
    }
    row = {"id": "s", "messages": [{"role": "assistant", "content": "ok", "tool_calls": [call]}]}
    t = import_one(tmp_path, out_dir, row)
    got = t["messages"][0]["tool_calls"][0]
    assert got["arguments"] == {"note": "order #W2378156 call [phone]", "id": "#W2378156"}
    assert got["result"] == "item_4155550100 for [phone]"


def test_string_tool_result_is_scrubbed(tmp_path: Path, out_dir: Path) -> None:
    call = {"name": "t", "arguments": {}, "result": "contact jo@example.com"}
    row = {"id": "s", "messages": [{"role": "assistant", "content": "x", "tool_calls": [call]}]}
    t = import_one(tmp_path, out_dir, row)
    assert t["messages"][0]["tool_calls"][0]["result"] == "contact [email]"


def test_scrub_field_replaces_values_by_key_anywhere(tmp_path: Path, out_dir: Path) -> None:
    call = {
        "name": "t",
        "arguments": {"ssn": "abcxyz", "nested": {"ssn": "deep", "keep": "y"}, "card": {"n": "1"}},
        "result": {"rows": [{"ssn": "999", "name": "n"}], "token": "tok-1"},
    }
    row = {
        "id": "s",
        "messages": [{"role": "assistant", "content": "ssn stays in text", "tool_calls": [call]}],
        "meta": {"ssn": "m-secret", "other": "o", "deep": {"token": "t2"}},
    }
    t = import_one(
        tmp_path,
        out_dir,
        row,
        "--scrub-field",
        "ssn",
        "--scrub-field",
        "token",
        "--scrub-field",
        "card",
    )
    got = t["messages"][0]["tool_calls"][0]
    assert got["arguments"] == {
        "ssn": "[scrubbed]",
        "nested": {"ssn": "[scrubbed]", "keep": "y"},
        "card": "[scrubbed]",
    }
    assert got["result"] == {"rows": [{"ssn": "[scrubbed]", "name": "n"}], "token": "[scrubbed]"}
    assert t["meta"] == {"ssn": "[scrubbed]", "other": "o", "deep": {"token": "[scrubbed]"}}
    assert t["messages"][0]["text"] == "ssn stays in text"


def test_without_scrub_field_keyed_values_are_kept(tmp_path: Path, out_dir: Path) -> None:
    call = {"name": "t", "arguments": {"ssn": "abcxyz"}, "result": {"token": "tok-1"}}
    row = {
        "id": "s",
        "messages": [{"role": "assistant", "content": "x", "tool_calls": [call]}],
        "meta": {"ssn": "m"},
    }
    t = import_one(tmp_path, out_dir, row)
    assert t["messages"][0]["tool_calls"][0]["arguments"] == {"ssn": "abcxyz"}
    assert t["messages"][0]["tool_calls"][0]["result"] == {"token": "tok-1"}
    assert t["meta"] == {"ssn": "m"}


# ------------------------------------------------------------ tau2


def sim(task_id: str, trial: int, reward: float, messages: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "trial": trial,
        "messages": messages,
        "reward_info": {"reward": reward, "reward_breakdown": {"DB": reward}},
        "duration": 3.25,
        "termination_reason": "agent_stop",
    }


def write_results(root: Path, task: str, attempt: str, sims: list[dict[str, Any]]) -> Path:
    return write_json(
        root / "tasks" / task / "attempts" / attempt / "tau2-results.json",
        {
            "info": {"environment_info": {"endpoint": "https://secret-endpoint.example/v1"}},
            "simulations": sims,
        },
    )


def tau2_tree(root: Path) -> None:
    write_results(
        root,
        "0",
        "0",
        [
            sim(
                "airline_1",
                0,
                1.0,
                [
                    {"role": "user", "content": "Cancel my booking", "tool_calls": None},
                    {
                        "role": "assistant",
                        "content": "Checking.",
                        "tool_calls": [
                            {"id": "c1", "name": "get_booking", "arguments": {"ref": "X9"}}
                        ],
                    },
                    {"role": "tool", "id": "c1", "content": "booking found for jo@example.com"},
                    {"role": "assistant", "content": "Done", "tool_calls": None},
                ],
            ),
            sim(
                "airline_1",
                1,
                0.0,
                [
                    {"role": "user", "content": "Cancel it", "tool_calls": None},
                    {"role": "assistant", "content": "No.", "tool_calls": None},
                ],
            ),
        ],
    )
    write_results(
        root,
        "1",
        "0",
        [sim("hotel_2", 0, 0.5, [{"role": "user", "content": "Hi", "tool_calls": None}])],
    )


def test_tau2_one_trace_per_simulation(tmp_path: Path, out_dir: Path) -> None:
    root = tmp_path / "tau2"
    tau2_tree(root)
    r = do_import("tau2", root, out_dir)
    assert r.returncode == 0, r.stderr
    traces = load_traces(out_dir)
    assert set(traces) == {"tau2-airline_1-0", "tau2-airline_1-1", "tau2-hotel_2-0"}

    a = traces["tau2-airline_1-0"]
    assert a["schema"] == SCHEMA
    assert a["scrubbed"] is True
    assert "tau2" in a["source"]
    assert a["meta"] == {"reward": 1.0, "task_id": "airline_1"}
    assert clean(a["messages"]) == [
        {"role": "user", "text": "Cancel my booking", "tool_calls": []},
        {
            "role": "assistant",
            "text": "Checking.",
            "tool_calls": [
                {
                    "name": "get_booking",
                    "arguments": {"ref": "X9"},
                    "result": "booking found for [email]",
                }
            ],
        },
        {"role": "assistant", "text": "Done", "tool_calls": []},
    ]
    b = traces["tau2-airline_1-1"]
    assert b["meta"] == {"reward": 0.0, "task_id": "airline_1"}
    assert [m["role"] for m in b["messages"]] == ["user", "assistant"]
    assert traces["tau2-hotel_2-0"]["meta"] == {"reward": 0.5, "task_id": "hotel_2"}


def test_tau2_never_copies_info_block(tmp_path: Path, out_dir: Path) -> None:
    root = tmp_path / "tau2"
    tau2_tree(root)
    assert do_import("tau2", root, out_dir).returncode == 0
    for p in out_dir.glob("*.json"):
        text = p.read_text(encoding="utf-8")
        assert "secret-endpoint" not in text
        assert "environment_info" not in text
        assert "info" not in json.loads(text).get("meta", {})


def test_tau2_scrub_field_applies_to_meta_and_results(tmp_path: Path, out_dir: Path) -> None:
    root = tmp_path / "tau2"
    tau2_tree(root)
    r = do_import("tau2", root, out_dir, "--scrub-field", "task_id")
    assert r.returncode == 0, r.stderr
    t = load_traces(out_dir)["tau2-airline_1-0"]
    assert t["meta"] == {"reward": 1.0, "task_id": "[scrubbed]"}


def test_tau2_malformed_file_exits_2_names_file_writes_nothing(
    tmp_path: Path, out_dir: Path
) -> None:
    root = tmp_path / "tau2"
    tau2_tree(root)
    bad = root / "tasks" / "2" / "attempts" / "0" / "tau2-results.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("{not json", encoding="utf-8")
    r = do_import("tau2", root, out_dir)
    assert r.returncode == 2
    assert "tau2-results.json" in r.stderr
    assert files_under(out_dir) == []


def test_tau2_missing_input_exits_2(tmp_path: Path, out_dir: Path) -> None:
    r = do_import("tau2", tmp_path / "nope", out_dir)
    assert r.returncode == 2
    assert files_under(out_dir) == []
