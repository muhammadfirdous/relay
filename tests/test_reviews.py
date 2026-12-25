"""Exercise batch review through the same HTTP and stdio MCP interfaces as Relay."""

import asyncio
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from relay.app import create_app
from relay.client import connect
from relay.model import ContextLimit, Model
from relay.reviews import MAX_FILES, new_review, run_review, windows
from relay.workspace import Workspace


class ReviewModel:
    available = True
    endpoint = ""
    name = "Review fixture"

    def __init__(self):
        self.prompts = []
        self.reply = '{"findings": []}'
        self.split = False
        self.slow = False

    async def ask(self, role, prompt, limit, schema):
        assert role == "code reviewer"
        assert "findings" in schema["required"]
        self.prompts.append(prompt)
        if self.split and len(self.prompts) == 1:
            raise ContextLimit("Split this request")
        if self.slow:
            await asyncio.sleep(20)
        return self.reply


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.py").write_text("def area(a, b):\n    return a * b\n")
    (root / "b.py").write_text("from a import area\nprint(area(3))\n")
    (root / "unselected.py").write_text("raise Exception('do not run or read me')\n")
    return Workspace(root, tmp_path / "store")


@pytest.fixture
def review_client(project):
    model = ReviewModel()
    with TestClient(
        create_app(project, model),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        yield c, model


def create(c, paths, focus="Review correctness"):
    res = c.post("/api/reviews", json={"paths": paths, "request": focus})
    assert res.is_success, res.text
    return "/api/tasks/" + res.json()["id"]


def finish(c, route):
    for _ in range(200):
        task = c.get(route).json()
        if task["status"] != "running":
            return task
        time.sleep(0.02)
    pytest.fail("Task did not finish")


def test_review_batch_is_read_only_and_persisted(review_client, project):
    c, model = review_client
    project.index("notes.txt", b"Correctness requires two parameters")
    original = {path: project.read(path) for path in project.files()}
    model.reply = json.dumps(
        {
            "findings": [
                {
                    "file": "2",
                    "quote": "print(area(3))",
                    "issue": "Missing second argument.",
                    "suggestion": "Supply both dimensions.",
                }
            ]
        }
    )
    route = create(c, ["a.py", "b.py"])
    task = finish(c, route)
    assert task["status"] == "reviewed"
    assert len(model.prompts) == 1
    prompt = model.prompts[0]
    assert "def area(a, b)" in prompt and "print(area(3))" in prompt
    assert "do not run or read me" not in prompt
    assert "two parameters" in prompt
    assert task["files"] == [] and "snapshots" not in task
    assert task["findings"][0]["path"] == "b.py"
    assert task["findings"][0]["line"] == 2
    assert task["findings"][0]["related"] == "a.py"
    assert [m["detail"] for m in task["calls"] if m["name"] == "read_file"] == [
        "a.py",
        "b.py",
    ]
    assert "b.py:2" in c.get(route + "/report").text
    assert c.get(route + "/patch").status_code == 409
    for action in ("apply", "undo", "discard"):
        assert c.post(route + "/" + action).status_code == 409
    assert (
        c.post("/api/tasks", json={"parent": task["id"], "request": "edit"}).status_code
        == 409
    )
    assert {path: project.read(path) for path in project.files()} == original
    project.path("a.py").write_text("# changed later")
    assert (
        c.get(route + "/snapshot", params={"path": "a.py"}).json()["text"]
        == original["a.py"]
    )
    assert (
        c.get(route + "/snapshot", params={"path": "unselected.py"}).status_code == 404
    )


def test_selection_bounds_and_isolation(review_client, project):
    c, model = review_client
    for paths in (
        [],
        ["a.py"] * 2,
        ["../a.py"],
        ["./a.py"],
        ["missing.py"],
        [".git/config"],
        ["a.py"] * 21,
    ):
        assert c.post("/api/reviews", json={"paths": paths}).status_code in (400, 422)
    (project.root / "one.py").write_text("x" * 70000)
    (project.root / "two.py").write_text("x" * 60000)
    assert (
        c.post("/api/reviews", json={"paths": ["one.py", "two.py"]}).status_code == 400
    )
    assert not model.prompts and project.history() == []


def test_full_selection_and_rebatching(review_client, project):
    c, model = review_client
    names = [f"source{i}.js" for i in range(MAX_FILES)]
    for i, name in enumerate(names):
        (project.root / name).write_text(f"export const value{i} = {i};")
    model.split = True
    task = finish(c, create(c, names))
    assert task["status"] == "reviewed"
    assert task["passes"] == 3
    assert task["notes"][-1]["cross"]
    assert all(x in model.prompts[-1] for x in names)
    assert [p for note in task["notes"][:-1] for p in note["paths"]] == names


def test_no_character_loss_in_large_reviews():
    original = {"a.js": "a" * 50000, "b.js": "λ\n" * 21000, "empty.md": ""}
    packed = list(windows(original.items()))
    for path, text in original.items():
        parts = [piece for batch in packed for name, piece in batch if name == path]
        assert parts and "".join(parts) == text


def test_bad_output_is_never_a_clean_review(review_client):
    c, model = review_client
    project_path = ["a.py", "unselected.py"]
    model.reply = "{}"
    t = finish(c, create(c, project_path))
    assert t["status"] == "partial" and t["warnings"]
    model.reply = json.dumps(
        {
            "findings": [
                {
                    "file": "2",
                    "quote": "invented line",
                    "issue": "bug",
                    "suggestion": "fix",
                }
            ]
        }
    )
    t = finish(c, create(c, project_path))
    assert not t["findings"] and t["warnings"]


def test_source_errors_and_no_execution(review_client, project):
    c, _ = review_client
    project.path("b.py").write_text("def bad(\n")
    (project.root / "broken.xml").write_text("<layout>\n</wrong>")
    (project.root / "merge.js").write_text("let x;\n<<<<<<< HEAD\nx = 1;\n")
    paths = ["broken.xml", "b.py", "merge.js", "unselected.py"]
    task = finish(c, create(c, paths))
    assert task["status"] == "reviewed"
    assert {f["path"] for f in task["findings"]} == set(paths[:3])


def test_android_links_compare_only_selected_resources(review_client, project):
    c, _ = review_client
    entry = "app/src/main/java/pkg/Activity.java"
    layout = "app/src/main/res/layout/home.xml"
    strings = "app/src/main/res/values/strings.xml"
    data = {
        entry: "setContentView(R.layout.home);\nfield = findViewById(R.id.width);\ngetString(R.string.title);",
        layout: '<View xmlns:android="http://schemas.android.com/apk/res/android" android:id="@+id/height" />',
        strings: '<resources><string name="title">App</string></resources>',
    }
    for path, body in data.items():
        (project.root / path).parent.mkdir(parents=True, exist_ok=True)
        (project.root / path).write_text(body)
    assert not finish(c, create(c, [entry, strings]))["findings"]
    t = finish(c, create(c, list(data)))
    assert len(t["findings"]) == 1
    f = t["findings"][0]
    assert (f["path"], f["line"], f["related"]) == (entry, 2, layout)
    (project.root / layout).write_text(data[layout].replace("height", "width"))
    fixed = finish(c, create(c, list(data)))
    assert not fixed["findings"] and all(c["ok"] for c in fixed["checks"])


def test_cancellation(review_client):
    c, model = review_client
    model.slow = True
    route = create(c, ["a.py", "b.py"])
    for _ in range(100):
        if model.prompts:
            break
        time.sleep(0.02)
    assert model.prompts
    assert c.post(route + "/stop").json()["status"] == "cancelled"
    assert c.get(route + "/report").status_code == 409


@pytest.mark.skipif(
    not os.getenv("RELAY_GGUF") or os.getenv("RELAY_BASE_URL"),
    reason="Optional local model",
)
def test_live_review(project):
    async def run():
        task = new_review(
            ["a.py", "b.py"], "Check the function call arguments.", "Demo"
        )
        async with connect(project) as tools:
            await run_review(task, project, tools, Model())
        assert task["status"] == "reviewed"
        assert task["notes"][0]["paths"] == ["a.py", "b.py"]
        assert task["before"] == task["after"] == {}

    asyncio.run(run())


def test_python_calls_respect_defaults_aliases_and_scope(review_client, project):
    c, _ = review_client
    project.path("a.py").write_text(
        "def area(width, height=1):\n    return width*height\n"
    )
    project.path("b.py").write_text(
        "from a import area as size\nsize(3)\nsize(2, 4)\nsize()\nsize(1, 2, 3)\n"
    )
    task = finish(c, create(c, ["a.py", "b.py"]))
    assert [f["line"] for f in task["findings"]] == [4, 5]
    assert all(f["related"] == "a.py" for f in task["findings"])
    assert not finish(c, create(c, ["b.py"]))["findings"]


def test_anchored_model_findings_are_deduplicated(review_client, project):
    c, model = review_client
    project.path("b.py").write_text("from a import area\nprint(area(3,4) / 0)\n")
    issue = {
        "file": "2",
        "quote": "print(area(3,4) / 0)",
        "issue": "Division by zero",
        "suggestion": "Use the nonzero count.",
    }
    model.reply = json.dumps({"findings": [issue, issue]})
    task = finish(c, create(c, ["a.py", "b.py"]))
    assert len(task["findings"]) == 1
    assert task["findings"][0]["origin"] == "Model"
    assert task["findings"][0]["line"] == 2


def test_dismiss_and_reopen_preserve_source_and_observation(review_client, project):
    c, _ = review_client
    route = create(c, ["a.py", "b.py"])
    task = finish(c, route)
    original = task["findings"][0]
    endpoint = "/api/reviews/" + task["id"] + "/findings/"
    assert c.post(endpoint + "-1", json={"reason": "test"}).status_code == 404
    assert c.post(endpoint + "0", json={"reason": " "}).status_code == 400
    assert c.post(endpoint + "0", json={"reason": "Verified on device."}).is_success
    assert "Verified on device." in c.get(route + "/report").text
    assert c.get(route).json()["findings"][0]["message"] == original["message"]
    assert c.post(endpoint + "0", json={"reason": None}).is_success
    assert c.get(route).json()["findings"][0] == original
    assert project.read("b.py").endswith("print(area(3))\n")
