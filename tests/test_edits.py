"""Multi-file proposals, apply/undo safeguards and failure recovery."""

import asyncio
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from relay.app import create_app
from relay.edits import change_lines, instruction
from relay.workspace import Workspace


def op(line, code, action="replace", end=None):
    return {
        "line": line,
        "through": line if end is None else end,
        "action": action,
        "code": code,
    }


class BatchModel:
    available = True
    endpoint = ""
    name = "Batch fixture"

    def __init__(self):
        self.calls = []
        self.reject = False
        self.fail = False
        self.slow = False

    async def ask(self, role, prompt, limit, schema):
        self.calls.append((role, prompt))
        if role == "reviewer":
            return json.dumps({"ok": not self.reject, "review": "Checked both files."})
        assert role == "developer"
        if self.slow:
            await asyncio.sleep(20)
        if "Current math_ops.py" in prompt:
            return json.dumps({"edits": [op(1, "def total(a,b): return a + b")]})
        return json.dumps(
            {"edits": [op(999 if self.fail else 2, "assert total(2,3) == 5")]}
        )


@pytest.fixture
def batch(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "math_ops.py").write_text("def total(a,b): return a - b\n")
    (root / "test_ops.py").write_text(
        "from math_ops import total\nassert total(2,3) == -1\n"
    )
    (root / "readme.md").write_text("not selected\n")
    w = Workspace(root, tmp_path / "store")
    model = BatchModel()
    with TestClient(
        create_app(w, model),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        yield c, w, model


def original(w):
    return {p: w.read(p) for p in w.files()}


def start(c, paths=None, **kw):
    if not kw:
        kw = {"request": "Fix addition and the assertion."}
    res = c.post(
        "/api/edits", json={"paths": paths or ["math_ops.py", "test_ops.py"], **kw}
    )
    assert res.is_success, res.text
    return "/api/tasks/" + res.json()["id"]


def finish(c, route):
    for _ in range(200):
        t = c.get(route).json()
        if t["status"] != "running":
            return t
        time.sleep(0.02)
    pytest.fail("Timed out")


def test_shared_context_preview_combined_apply_undo(batch):
    c, w, model = batch
    baseline = original(w)
    route = start(c)
    t = finish(c, route)
    assert t["status"] == "ready" and len(t["files"]) == 2
    assert original(w) == baseline
    assert [r for r, _ in model.calls] == ["developer", "developer", "reviewer"]
    assert "def total(a,b): return a + b" in model.calls[1][1]
    assert "not selected" not in str(model.calls)
    assert all(n in model.calls[-1][1] for n in t["paths"])
    assert c.get(route + "/patch").text.count("diff --git") == 2
    assert c.post(route + "/apply").json()["status"] == "applied"
    assert w.read("math_ops.py").endswith("a + b\n")
    assert w.read("test_ops.py").endswith("== 5\n")
    assert c.post(route + "/apply").status_code == 409
    assert c.post(route + "/undo").json()["status"] == "ready"
    assert original(w) == baseline


def test_exact_replace_twenty_files_no_llm(batch):
    c, w, model = batch
    model.available = False
    paths = [f"f{i}.js" for i in range(20)]
    for name in paths:
        (w.root / name).write_bytes(b"// old\r\nconst old = 2;\r\n")
    baseline = original(w)
    route = start(c, paths, find="old", replacement="renamed")
    t = finish(c, route)
    assert t["status"] == "ready" and not model.calls
    assert len(t["files"]) == 20
    assert c.post(route + "/apply").is_success
    assert all(w.read(p) == "// renamed\r\nconst renamed = 2;\r\n" for p in paths)
    assert c.post(route + "/undo").is_success and original(w) == baseline


def test_guards_for_skipped_files_and_stale_text(batch):
    c, w, _ = batch
    route = start(
        c,
        ["math_ops.py", "test_ops.py", "readme.md"],
        find="total",
        replacement="sum_all",
    )
    t = finish(c, route)
    assert t["skipped"] == ["readme.md"]
    assert "guards" not in t
    w.path("readme.md").write_text("total")
    changed = original(w)
    assert c.post(route + "/apply").status_code == 409
    assert original(w) == changed
    w.path("readme.md").write_text("not selected\n")
    w.path("test_ops.py").write_text("# newer version")
    changed = original(w)
    assert c.post(route + "/apply").status_code == 400
    assert original(w) == changed


def test_block_bad_python_and_bad_xml(batch):
    c, w, _ = batch
    (w.root / "one.xml").write_text("<resources/>")
    errors = [(["math_ops.py", "test_ops.py"], "total", "("), (["one.xml"], "/>", ">")]
    for paths, find, replacement in errors:
        route = start(c, paths, find=find, replacement=replacement)
        t = finish(c, route)
        assert t["status"] == "blocked" and not all(x["ok"] for x in t["checks"])
        assert c.post(route + "/apply").status_code == 409


def test_model_failure_never_exposes_partial_proposal(batch):
    c, w, model = batch
    baseline = original(w)
    model.fail = True
    route = start(c)
    t = finish(c, route)
    assert t["status"] == "failed" and not t["files"]
    assert (
        c.post(route + "/apply").status_code == 409
        and c.get(route + "/patch").status_code == 409
    )
    assert original(w) == baseline
    model.fail = False
    model.reject = True
    route = start(c)
    assert finish(c, route)["status"] == "blocked"
    assert c.post(route + "/apply").status_code == 409
    assert original(w) == baseline


def test_cancel_multi_edit(batch):
    c, w, model = batch
    model.slow = True
    original_files = original(w)
    route = start(c)
    for _ in range(100):
        if model.calls:
            break
        time.sleep(0.01)
    assert model.calls
    assert c.post(route + "/stop").json()["status"] == "cancelled"
    assert original_files == original(w)
    assert c.post(route + "/apply").status_code == 409


def test_invalid_input_and_no_matches(batch):
    c, w, _ = batch
    for paths in (
        [],
        ["math_ops.py"] * 2,
        ["./math_ops.py"],
        ["math_ops.py", "../test.py"],
        ["x.js"] * 21,
    ):
        assert c.post(
            "/api/edits", json={"paths": paths, "request": "edit"}
        ).status_code in (400, 422)
    for fields in ({"find": ""}, {"find": "a", "replacement": "a"}, {"request": "  "}):
        assert (
            c.post("/api/edits", json={"paths": ["math_ops.py"], **fields}).status_code
            == 400
        )
    assert (
        finish(c, start(c, find="never_here", replacement="anything"))["status"]
        == "failed"
    )
    w.path("readme.md").write_text("x" * 10001)
    assert finish(c, start(c, ["readme.md"]))["status"] == "failed"


def test_rollback_on_second_write(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("a.js", "b.js"):
        (root / name).write_text("one")
    w = Workspace(root, tmp_path / "store")
    files = original(w)
    real = os.replace

    def interrupt(src, dest):
        if dest.name == "b.js":
            raise OSError("Disk error")
        real(src, dest)

    monkeypatch.setattr(os, "replace", interrupt)
    with pytest.raises(ValueError, match="No changes were kept"):
        w.replace(files, dict.fromkeys(files, "two"))
    assert original(w) == files
    assert sorted(p.name for p in root.iterdir()) == ["a.js", "b.js"]


def test_line_ranges_and_scope():
    src = "if True:\r\n    print(1)\r\n# end"
    result = change_lines(
        src, {"edits": [op(2, "print(2)", "insert_after"), op(1, "if False:")]}
    )
    assert result == "if False:\r\n    print(1)\r\n    print(2)\r\n# end"
    assert change_lines("a", {"edits": [op(1, "b", "insert_after")]}) == "a\nb"
    for edits in (
        [op(0, "bad")],
        [op(4, "bad")],
        [op(1, "x", end=2), op(2, "y")],
        [op(1, "x") | {"path": "a.py"}],
        [op(1, "") | {"action": "insert_after"}],
    ):
        with pytest.raises(ValueError):
            change_lines(src, {"edits": edits})
    req = "Shared request\na.py: edit A\nb.py: edit B"
    assert instruction(req, ["a.py", "b.py"], "a.py") == "Shared request\na.py: edit A"
