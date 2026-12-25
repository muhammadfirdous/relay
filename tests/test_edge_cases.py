"""Exercise the real test drivers, the edit API and the Apply guard."""

import asyncio
import json
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from relay import edge_cases as edges
from relay import recovery
from relay.app import create_app
from relay.workspace import Workspace


def test_only_simple_functions_are_eligible():
    assert edges.signature("a.py", "def plus(x,y): return x+y")["params"] == ["x", "y"]
    for path, source in [
        ("a.js", "function f(x) { return x; }"),
        ("a.js", "export function f(x) { return fetch(x); }"),
        ("a.py", "def f(x): return open(x)"),
        ("a.py", "import os\ndef f(x): return x"),
        ("a.py", "def f(x): return x\ndef g(x): return x"),
        ("a.py", "async def f(x): return x"),
        ("a.py", "def f(x=1): return x"),
        ("a.py", "def f(x):"),
        ("a.kt", "fun f(x: Int): Int = x"),
    ]:
        assert edges.signature(path, source) is None


def test_reject_malformed_and_conflicting_cases():
    row = {"args": [3], "expected": 6}
    for invalid in [
        {"args": [4], "expected": False, "code": "print(1)"},
        {"args": [], "expected": 2},
        {"args": [{"raw": "untrusted"}], "expected": 2},
        {"args": [[1] * 11], "expected": 3},
        {"args": [7], "expected": float("inf")},
        {"args": [1], "expected": "x" * 201},
    ]:
        assert edges.clean_cases(json.dumps({"cases": [invalid, row, row]}), 1) == [row]
    assert not edges.clean_cases(
        json.dumps({"cases": [row, dict(row, expected=7), row]}), 1
    )
    with pytest.raises(ValueError):
        edges.clean_cases(json.dumps({"cases": [row] * 6}), 1)


def suite(path, source, rows, **kw):
    return {
        **edges.signature(path, source),
        "cases": [{"args": [x], "expected": y} for x, y in rows],
        "immutable": True,
        "fresh": False,
        **kw,
    }


def child(path, source, rows, **kw):
    tests = [suite(path, source, rows, **kw)]
    return asyncio.run(edges.run(tests, {path: source.encode()}))


def test_real_python_driver_data_types_and_exceptions(tmp_path):
    marker = tmp_path / "marker"
    attack = f"__import__('pathlib').Path({str(marker)!r}).touch()"
    source = "def identity(x):\n    return x"
    report = child(
        "identity.py",
        source,
        [(attack, attack), (0, False), (None, None), ("á\t\n", "á\t\n")],
    )
    assert report["failed"] == 1 and not marker.exists()
    assert report["rows"][1]["ok"] is False
    report = child(
        "pair.py", "def pair(x): return (x, 1 / x)", [(0, None), (2, [2, 0.5])]
    )
    assert report["failed"] == 1 and "ZeroDivisionError" in report["detail"]
    r = child("a.py", "def f(x):\n    x.sort()\n    return x", [([3, 1], [1, 3])])
    assert "Input was modified" in r["detail"]


@pytest.mark.skipif(not shutil.which("node"), reason="Node is unavailable")
def test_real_js_driver_regex_blank_and_array_identity():
    rows = [(" \tA  B\nC   ", "A B C"), ("   ", "")]
    bad = "export function clean(x) { return x.trim(); }"
    good = r'export function clean(x) { return x.trim().replace(/\s+/g," "); }'
    assert child("people.js", bad, rows)["failed"] == 1
    assert child("people.js", good, rows)["failed"] == 0
    same = "export function f(x) { return x; }"
    result = child("f.mjs", same, [([2], [2])], fresh=True)
    assert "reused the input" in result["detail"]
    assert (
        child("f.mjs", "export function f(x) { return undefined; }", [(1, None)])[
            "failed"
        ]
        == 1
    )


def test_nested_invalid_domain():
    subject = (
        "def contains(start1,end1,start2,end2): return start1 < end2 and start2 < end1"
    )
    hints = edges.probes(
        ["start1", "end1", "start2", "end2"],
        "Reject empty or reversed ranges.",
        subject,
    )
    assert "5, 5" in hints and "7, 2" in hints
    assert "false" not in hints.lower()
    assert not edges.probes(["x", "y"], "Multiply two numbers", subject)


class Designer:
    name = "Test model"
    available = True
    endpoint = ""

    def __init__(self, mode):
        self.mode = mode
        self.questions = []
        self.corrections = []

    async def design_cases(self, prompt, schema):
        self.questions.append(prompt)
        assert "answer - 1" not in prompt and "test_private" not in prompt
        if self.mode == "invalid":
            return "{}"
        if "cases" in schema["properties"]:
            return json.dumps(
                {
                    "cases": [
                        {"args": [x], "expected": y}
                        for x, y in [(0, 0), (-2, 0), (4, 4), (100, 3456)]
                    ]
                }
            )
        assert "3456" not in prompt
        return '{"results":[0,0,4,100]}'

    async def ask(self, role, prompt, limit, schema=None):
        if role == "reviewer":
            return '{"ok":true,"review":"Reviewed."}'
        if schema:
            assert "edits" in schema["properties"]
            return json.dumps(
                {
                    "edits": [
                        {
                            "action": "replace",
                            "line": 2,
                            "through": 2,
                            "code": "    return answer - 1 if answer < 0 else answer",
                        }
                    ]
                }
            )
        self.corrections.append(prompt)
        assert "floor_zero(-2) expected 0, got -3" in prompt
        if self.mode == "wrong":
            return "def change_signature(x): return 42"
        return "def floor_zero(answer):\n    return max(answer, 0)"


@pytest.mark.parametrize("mode", ["success", "wrong", "invalid", "literal"])
def test_real_preview_freezes_cases_across_repair_and_apply(tmp_path, mode):
    root = tmp_path / "repo"
    root.mkdir()
    source = "def floor_zero(answer):\n    return answer\n"
    test = """import unittest
from limits import floor_zero
class Limits(unittest.TestCase):
    def test_private(self):
        self.assertEqual(floor_zero(6), 6)
"""
    (root / "limits.py").write_text(source)
    (root / "test_limits.py").write_text(test)
    w = Workspace(root, tmp_path / "state")
    model = Designer(mode)
    with TestClient(
        create_app(w, model),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        assert c.get("/api/state").json()["edgeTestsSupported"]
        c.post("/api/testing", json={"plan": "python"}).raise_for_status()
        data = {"paths": ["limits.py"], "request": "Clamp negatives to zero."}
        if mode == "literal":
            data.update(find="return answer", replacement="return max(answer, 0)")
        job = c.post("/api/edits", json=data).raise_for_status().json()["id"]
        route = "/api/tasks/" + job
        for _ in range(400):
            t = c.get(route).json()
            if t["status"] != "running":
                break
            time.sleep(0.03)
        assert {p.name for p in root.iterdir()} == {"limits.py", "test_limits.py"}
        assert w.read("limits.py") == source and w.read("test_limits.py") == test
        if mode in {"literal", "invalid"}:
            assert "edgeTests" not in t and t["status"] == "ready", t
            assert c.get(route + "/edge-tests").status_code == 404
            if mode == "literal":
                assert not model.questions
            else:
                assert "Could not generate" in str(t["events"])
            return
        assert len(model.questions) == 2
        assert t["runs"][1]["edges"]["failed"] == 1
        assert t["edgeTests"][0]["unconfirmed"] == 1
        if mode == "wrong":
            assert t["status"] == "blocked" and len(model.corrections) == 2
            assert c.post(route + "/apply").status_code == 409
            return
        assert t["status"] == "ready", t
        assert len(model.corrections) == 1 and len(t["repairs"]) == 1
        assert t["runs"][-1]["edges"]["failed"] == 0
        assert t["runs"][-1]["total"] == 4
        assert c.get(route + "/edge-tests").json()["suites"] == t["edgeTests"]
        assert (
            c.get(
                route + "/edge-tests", headers={"origin": "https://other.invalid"}
            ).status_code
            == 403
        )
        saved = w.task(job)
        saved["edgeTests"][0]["cases"][0]["expected"] = 42
        w.save(saved)
        assert c.post(route + "/apply").status_code == 409
        saved["edgeTests"] = t["edgeTests"]
        w.save(saved)
        c.post(route + "/apply").raise_for_status()
        assert "max(answer, 0)" in w.read("limits.py")
        c.post(route + "/undo").raise_for_status()
        assert w.read("limits.py") == source


def test_after_apply_repair_cannot_regress_generated_tests(monkeypatch):
    phases = []

    async def successful(config, phase, files):
        phases.append(phase)
        return {"ok": True}

    monkeypatch.setattr(recovery, "run_command", successful)
    source = "def square(x): return x + x"
    task = {"deployment": {}, "edgeTests": [suite("lib.py", source, [(-3, 9)])]}
    repair = recovery.Repair(None, task, {}, None, None)
    attempt = {}
    with pytest.raises(recovery.Rejected, match="expected 9"):
        asyncio.run(
            repair.validate(
                {"lib.py": source.encode()}, attempt, lambda _: None, lambda: None
            )
        )
    assert phases == ["test"] and attempt["edges"]["failed"] == 1


def test_multi_file_prompts_do_not_mix_goals():
    task = {
        "request": "Retain the API.\na.py: always return a new list\nb.js: round up",
        "paths": ["a.py", "b.js"],
    }
    assert edges.goal(task, "a.py") == "Retain the API.\na.py: always return a new list"
    assert edges.goal(task, "b.js") == "Retain the API.\nb.js: round up"


def test_interval_controls_exercise_containment_both_ways():
    source = "def intersects(start,stop,lo,hi):\n    return start < hi and lo < stop"
    signature = edges.signature("schedule.py", source)
    hints = edges.probes(
        signature["params"], "False for reversed or empty intervals.", source
    )
    rows = json.loads("[" + hints.partition(": ")[2].partition(". Then")[0] + "]")
    assert any(a < c < d < b for a, b, c, d in rows)
    assert any(c < a < b < d for a, b, c, d in rows)
    assert any(a < c == d < b for a, b, c, d in rows)
    assert any(c < b < a < d for a, b, c, d in rows)


def test_one_test_driver_per_edited_source_and_no_project_files():
    source = "def flip(x): return not x"
    second = "def inc(x): return x+1"
    cases = [
        suite("a.py", source, [(False, True)]),
        suite("nested/b.py", second, [(1, 3)]),
    ]
    result = asyncio.run(
        edges.run(cases, {"a.py": source.encode(), "nested/b.py": second.encode()})
    )
    assert result["failed"] == 1 and result["rows"][1]["path"] == "nested/b.py"
    assert "inc(1)" in result["detail"]


def test_blind_predictions_cannot_view_output_or_draft():
    class Probe:
        async def design_cases(self, prompt, schema):
            assert "new_code" not in prompt and "magic_answer" not in prompt
            return '{"results":[0]}'

    cases = [{"args": [4], "expected": "magic_answer"}]
    target = edges.signature("a.py", "def sample(x): return 'new_code'")
    assert (
        asyncio.run(edges.confirm(Probe(), target, "Compute the answer.", cases)) == []
    )


def test_mixed_scalar_confirmations_cannot_be_wrapped_in_lists():
    class Mixed:
        async def design_cases(self, prompt, schema):
            assert schema["properties"]["results"]["items"] == edges.SCALAR
            return '{"results":[0,false,"",null]}'

    rows = [{"args": [x], "expected": x} for x in [0, False, "", None]]
    target = edges.signature("a.js", "export function keep(x) {return x;}")
    assert (
        asyncio.run(edges.confirm(Mixed(), target, "Keep falsy values.", rows)) == rows
    )


def test_missing_value_policy_requires_an_explicit_request():
    class Missing:
        async def design_cases(self, prompt, schema):
            if "cases" in schema["properties"]:
                return '{"cases":[{"args":[null],"expected":""},{"args":["a"],"expected":"a"}]}'
            if schema["properties"]["results"]["minItems"] == 2:
                return '{"results":["","a"]}'
            return '{"results":["a"]}'

    source = "def format_value(x): return x"
    target = edges.signature("a.py", source)
    for request, n in [("Format a string", 1), ("Format a string or None", 2)]:
        data = asyncio.run(edges.design(Missing(), target, request, source))
        assert len(data["cases"]) == n
        assert data["unconfirmed"] == 2 - n
