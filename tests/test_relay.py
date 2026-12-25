import asyncio
import json
import os
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from relay.agents import new_task, run_task
from relay.app import create_app
from relay.checks import sample_tests
from relay.client import connect
from relay.diffs import view
from relay.model import Model
from relay.recipes import RECIPES
from relay.workspace import BASE, Workspace

HEADERS = {"X-Relay": "workspace"}


@pytest.fixture
def example(tmp_path):
    return Workspace(data=tmp_path)


@pytest.fixture
def client(example):
    with TestClient(
        create_app(example), base_url="http://localhost", headers=HEADERS
    ) as c:
        yield c


def test_mcp_stdio(example):
    async def verify():
        async with connect(example) as tools:
            assert {t["name"] for t in tools.catalog} == {
                "list_files",
                "read_file",
                "search_code",
                "search_docs",
                "check_python",
            }
            found = await tools.call("search_code", query="dispatch/events.py")
            assert found["matches"][0]["path"] == "dispatch/events.py"
            with pytest.raises(ValueError):
                await tools.call("read_file", path="../foo.py")
            result = await tools.call(
                "check_python", path="test.py", source="raise RuntimeError()"
            )
            assert result["ok"]  # this would raise if the tool ran the input
            assert not (
                await tools.call("check_python", path="test.py", source="if invalid")
            )["ok"]

    asyncio.run(verify())


def test_guided_runs(client):
    state = client.get("/api/state").json()
    assert len(state["tasks"]) == 3
    total_tests = 0
    for summary in state["tasks"]:
        task = client.get("/api/tasks/" + summary["id"]).json()
        assert task["status"] == "ready" and len(task["files"]) == 2
        assert [a["role"] for a in task["events"]] == [
            "Planner",
            "Developer",
            "Reviewer",
        ]
        assert all(c["ok"] for c in task["checks"])
        total_tests += sum(c["name"].startswith("test_") for c in task["checks"])
        if task["sample"] == "webhooks":
            passage = task["sources"][0]
            assert passage["page"] == 1 and passage["name"].endswith(".pdf")
            assert "1, 2 and 4 seconds" in passage["text"]
    assert total_tests == 10


def test_patch_roundtrip(client, example):
    item = client.get("/api/state").json()["tasks"][0]
    route = "/api/tasks/" + item["id"]
    before = {f: example.read(f) for f in example.files()}
    patch = client.get(route + "/patch").content
    if shutil.which("git"):
        subprocess.run(
            ["git", "apply", "--check", "-"], input=patch, cwd=example.root, check=True
        )
    assert client.post(route + "/apply").json()["status"] == "applied"
    assert client.post(route + "/apply").status_code == 409
    assert "MAX_RETRIES" in example.read("dispatch/webhooks.py")
    assert client.post(route + "/undo").json()["status"] == "ready"
    assert before == {f: example.read(f) for f in example.files()}


def test_stale_edits_rejected_before_any_write(client, example):
    route = "/api/tasks/" + example.history()[0]["id"]
    file1, file2 = RECIPES["webhooks"].paths
    first = example.read(file1)
    example.path(file2).write_text("# concurrent change")
    assert client.post(route + "/apply").status_code == 400
    assert example.read(file1) == first and example.read(file2) == "# concurrent change"
    assert client.post(route + "/discard").json()["status"] == "discarded"
    assert client.post(route + "/apply").status_code == 409


def test_documents(client):
    name = "another policy.txt"
    upload = {"file": (name, b"Zebra records require a purple tag.")}
    r = client.post("/api/docs", files=upload)
    assert r.is_success
    assert client.post("/api/docs", files=upload).status_code == 400
    url = "/api/docs/search?q=zebra"
    assert client.get(url).json()["sources"][0]["name"] == name
    assert client.delete("/api/docs/" + r.json()["doc"]).is_success
    assert client.get(url).json()["sources"] == []
    assert (
        client.post("/api/docs", files={"file": ("empty.pdf", b"invalid")}).status_code
        == 400
    )


def test_local_browser_guards(client):
    assert (
        client.get("/api/state", headers={"Host": "wrong.example"}).status_code == 400
    )
    assert (
        client.post(
            "/api/tasks", headers={"Origin": "https://wrong.example"}, json={}
        ).status_code
        == 403
    )
    assert (
        client.post("/api/tasks", headers={"X-Relay": "no"}, json={}).status_code == 403
    )


def test_boundaries(example, tmp_path):
    external = tmp_path / "outside.py"
    external.write_text("raise Exception()")
    (example.root / "link.py").symlink_to(external)
    (example.root / "linkdir").symlink_to(tmp_path)
    (example.root / ".hidden.py").write_text("pass")
    for target in [
        "link.py",
        "linkdir/outside.py",
        ".hidden.py",
        "../outside.py",
        str(external),
        ".env",
    ]:
        assert target not in example.files()
        with pytest.raises(ValueError):
            example.read(target)
    with pytest.raises(ValueError):
        sample_tests(
            "events", {p: "raise Exception()" for p in RECIPES["events"].paths}
        )


def test_escaped_diff():
    changes = view(
        {"before": {"x.html": "ok"}, "after": {"x.html": "<script>alert(1)</script>"}}
    )
    assert "<script>" not in changes[0]["rows"][1][3]


class ScriptedModel:
    name = "Fixture"
    endpoint = ""
    available = True

    def __init__(self, reject=False):
        self.developed = 0
        self.reject = reject

    async def ask(self, role, prompt, limit, schema=None):
        if role == "planner":
            return json.dumps(
                {
                    "title": "Add guard",
                    "path": "product.py",
                    "plan": "Reject negative volumes.",
                }
            )
        if role == "developer":
            self.developed += 1
            assert "volume must be positive" in prompt
            if self.developed == 1:
                return "def volume("  # force the syntax repair edge
            assert "never closed" in prompt
            return "def volume(x):\n    if x <= 0: raise ValueError\n    return x"
        return json.dumps({"ok": not self.reject, "review": "Reviewed the guard."})


@pytest.mark.parametrize("reject", [True, False])
def test_custom_graph(tmp_path, reject):
    root = tmp_path / "custom"
    root.mkdir()
    original = "def volume(x):\n    return x\n"
    (root / "product.py").write_text(original)
    w = Workspace(root, tmp_path / "app-data")
    w.index("policy.md", b"The volume must be positive.")
    with TestClient(
        create_app(w, ScriptedModel(reject)),
        base_url="http://localhost",
        headers=HEADERS,
    ) as c:
        assert c.get("/api/state").json()["tasks"] == []
        created = c.post("/api/tasks", json={"request": "Validate the volume"}).json()
        url = "/api/tasks/" + created["id"]
        for _ in range(150):
            task = c.get(url).json()
            if task["status"] != "running":
                break
            time.sleep(0.03)
        assert task["status"] == ("blocked" if reject else "ready"), task
        assert len(task["events"]) == 5
        assert w.read("product.py") == original
        assert c.post(url + "/apply").status_code == (409 if reject else 200)


@pytest.mark.skipif(
    not os.getenv("RELAY_GGUF") or os.getenv("RELAY_BASE_URL"),
    reason="Optional local inference",
)
def test_live_model(example):
    async def run():
        example.index("contacts.md", (BASE / "handbook/contacts.md").read_bytes())
        task = new_task(
            "In dispatch/contacts.py trim leading and trailing whitespace from email with strip() and lowercase it. Preserve internal characters and plus tags."
        )
        async with connect(example) as tools:
            await run_task(task, example, tools, Model())
        assert task["status"] == "ready"
        assert task["sources"][0]["name"] == "contacts.md"
        assert ".replace(" not in task["after"]["dispatch/contacts.py"]
        assert "lower()" in task["after"]["dispatch/contacts.py"]
        assert "strip()" in task["after"]["dispatch/contacts.py"]

    asyncio.run(run())


def test_header_is_preserved():
    from relay.agents import preserve_header

    original = '"""Billing module."""\n\n\ndef cost(): return 0\n'
    change = "def cost(): return 3\n"
    assert preserve_header(original, change, "Set cost to 3").startswith(
        '"""Billing module."""'
    )
    assert preserve_header(original, change, "Remove the docstring") == change


def test_reject_stale_undo(client, example):
    route = "/api/tasks/" + example.history()[0]["id"]
    assert client.post(route + "/apply").is_success
    name = RECIPES["webhooks"].paths[0]
    example.path(name).write_text("updated_by_user = True\n")
    assert client.post(route + "/undo").status_code == 400
    assert example.read(name) == "updated_by_user = True\n"
