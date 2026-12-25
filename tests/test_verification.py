"""Exercise real child processes and the same HTTP boundary as the browser."""

import asyncio
import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from relay import project_tests as runner
from relay.app import create_app
from relay.workspace import Workspace

ORIGINAL = "def twice(x):\n    return x * 2\n"
BROKEN = "    return x + 1"
FIXED = "    return x + x"
TEST = """import unittest, os
from pathlib import Path
from arithmetic import twice

class ArithmeticTest(unittest.TestCase):
    def test_twice(self):
        self.assertNotIn('RELAY_API_KEY',os.environ)
        Path('generated').write_text('scratch')
        self.assertEqual(twice(5),10)
"""


class Model:
    name = "Test developer"
    available = True
    endpoint = ""

    def __init__(self):
        self.fixes = []
        self.calls = []
        self.fail_again = False
        self.target = "arithmetic.py"

    async def ask(self, role, prompt, limit, schema=None):
        self.calls.append(role)
        if role == "planner":
            return json.dumps(
                {
                    "plan": "Edit arithmetic",
                    "title": "Double values",
                    "path": "arithmetic.py",
                }
            )
        if role == "reviewer":
            return '{"ok":true,"review":"Looks good."}'
        if not schema:
            return "def twice(x):\n" + BROKEN + "\n"
        if "edits" in schema["properties"]:
            line, code = 2, BROKEN
            if "Current test_twice.py" in prompt:
                line, code = 9, "        self.assertEqual(twice(5),6)"
            return json.dumps(
                {
                    "edits": [
                        {
                            "action": "replace",
                            "line": line,
                            "through": line,
                            "code": code,
                        }
                    ]
                }
            )
        self.fixes.append(prompt)
        return json.dumps(
            {
                "path": self.target,
                "line": 2,
                "through": 2,
                "code": f"    return {len(self.fixes)}" if self.fail_again else FIXED,
            }
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "example"
    (root / "tests").mkdir(parents=True)
    (root / "arithmetic.py").write_text(ORIGINAL)
    (root / "tests/test_twice.py").write_text(TEST)
    monkeypatch.setenv("RELAY_API_KEY", "do-not-inherit")
    w = Workspace(root, tmp_path / "data")
    model = Model()
    with TestClient(
        create_app(w, model),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        assert c.get("/api/state").json()["testing"]["plan"] == ""
        assert c.post("/api/testing", json={"plan": "python"}).is_success
        assert runner.enabled(Workspace(root, tmp_path / "data")) == "python"
        yield c, w, model
    assert not (root / "generated").exists()


def start(c, **kw):
    args = kw or {"request": "Refactor twice without changing its output."}
    args.setdefault("paths", ["arithmetic.py"])
    r = c.post("/api/edits", json=args)
    return "/api/tasks/" + r.raise_for_status().json()["id"]


def finish(c, route):
    for _ in range(350):
        item = c.get(route).json()
        if item["status"] != "running":
            return item
        time.sleep(0.03)
    pytest.fail("Timed out waiting for tests")


@pytest.mark.parametrize("single", [True, False])
def test_tests_repair_and_apply_guard(env, single):
    c, w, model = env
    route = (
        (
            "/api/tasks/"
            + c.post(
                "/api/tasks",
                json={"request": "Refactor twice", "path": "arithmetic.py"},
            ).json()["id"]
        )
        if single
        else start(c)
    )
    t = finish(c, route)
    assert t["status"] == "ready", t
    assert [r["ok"] for r in t["runs"]] == [True, False, True]
    assert len(t["repairs"]) == 1
    assert "6 != 10" in model.fixes[0]
    assert w.read("arithmetic.py") == ORIGINAL
    assert FIXED in c.get(route + "/patch").text
    assert BROKEN not in c.get(route + "/patch").text
    tests = w.root / "tests/test_twice.py"
    tests.write_text(TEST + "\n")
    assert c.post(route + "/apply").status_code == 409
    tests.write_text(TEST)
    assert c.post(route + "/apply").json()["status"] == "applied"
    assert FIXED in w.read("arithmetic.py")
    assert c.post(route + "/undo").json()["status"] == "ready"
    assert w.read("arithmetic.py") == ORIGINAL
    saved = w.task(t["id"])
    saved["after"]["arithmetic.py"] += "\n"
    w.save(saved)
    assert c.post(route + "/apply").status_code == 409


def test_exact_replace_cannot_evade_tests(env):
    c, w, model = env
    route = start(c, find="x * 2", replacement="x - 2")
    t = finish(c, route)
    assert t["status"] == "blocked" and len(t["runs"]) == 2
    assert not model.calls
    assert c.post(route + "/apply").status_code == 409
    assert w.read("arithmetic.py") == ORIGINAL


def test_budget_and_no_test_rewrite(env):
    c, w, model = env
    model.fail_again = True
    route = start(c)
    t = finish(c, route)
    assert len(t["repairs"]) == 2 and len(t["runs"]) == 4
    assert t["status"] == "blocked" and "verification" not in t
    assert c.post(route + "/apply").status_code == 409
    model.fail_again = False
    model.target = "tests/test_twice.py"
    route = start(
        c, paths=["arithmetic.py", "tests/test_twice.py"], request="Update both files"
    )
    t = finish(c, route)
    assert "original tests" in t["runs"][1]["label"] and not t["runs"][1]["ok"]
    assert t["status"] == "blocked" and t["repairs"] == []
    assert w.read("tests/test_twice.py") == TEST and w.read("arithmetic.py") == ORIGINAL


def test_bad_or_missing_baseline(env):
    c, w, model = env
    for body in [
        TEST.replace(",10)", ",0)"),
        "# No tests\n",
        TEST.replace(
            "    def test_twice", "    @unittest.skip('later')\n    def test_twice"
        ),
    ]:
        (w.root / "tests/test_twice.py").write_text(body)
        t = finish(c, start(c))
        assert t["status"] == "blocked" and len(t["runs"]) == 1
        assert not model.fixes


def test_opt_in_and_legacy_proposals(env):
    c, _w, model = env
    assert c.post("/api/testing", json={"plan": "android"}).status_code == 400
    assert c.post("/api/testing", json={"plan": "shell"}).status_code == 400
    assert c.post("/api/testing", json={"plan": ""}).is_success
    route = start(c)
    t = finish(c, route)
    assert t["status"] == "ready" and "runs" not in t
    assert c.post("/api/testing", json={"plan": "python"}).is_success
    assert c.post(route + "/apply").status_code == 409
    assert not model.fixes


def test_stop_and_timeout_fail_closed(env, monkeypatch):
    c, w, model = env
    (w.root / "tests/test_twice.py").write_text("import time\ntime.sleep(10)\n" + TEST)
    route = start(c)
    for _ in range(120):
        if "Original project" in c.get(route).json().get("progress", ""):
            break
        time.sleep(0.025)
    assert c.post(route + "/apply").status_code == 409
    assert c.post("/api/testing", json={"plan": ""}).status_code == 409
    assert c.post(route + "/stop").json()["status"] == "cancelled"
    monkeypatch.setitem(runner.TIMEOUT, "python", 0.15)
    result = finish(c, start(c))
    assert (
        result["status"] == "blocked"
        and "Stopped after" in result["checks"][-1]["detail"]
    )
    assert not model.fixes


def test_command_limits_output(tmp_path):
    code, out = asyncio.run(
        runner.command([sys.executable, "-c", "print('a'*100000)"], tmp_path, {}, 5)
    )
    assert code == 0 and len(out) == runner.MAX_OUTPUT


def test_android_report(tmp_path):
    results = tmp_path / "app/build/test-results/testDebugUnitTest"
    results.mkdir(parents=True)
    (results / "TEST-Calculator.xml").write_text(
        '<testsuite><testcase name="half" classname="Geometry"><failure message="wrong"/></testcase></testsuite>'
    )
    assert runner.android_report(tmp_path) == (
        ["Geometry.half"],
        [("Geometry.half", "wrong")],
        0,
    )


def test_check_panel_renders_all_attempts():
    """Node is optional for users installing the Python-only workbench."""
    import shutil
    import subprocess
    from pathlib import Path

    if not (node := shutil.which("node")):
        pytest.skip("Node unavailable")
    script = r"""
import {checks} from './relay/static/ui.js';
const runs=[
 {label:'Original project',ok:true,summary:'11 tests passed'},
 {label:'First draft',ok:false,summary:'1 of 11 tests failed',detail:'<unsafe>'},
 {label:'Repair 1',ok:true,summary:'11 tests passed',total:11}
];
for(let i=0;i<=3;i++){
 const html=checks({testPlan:"android",checks:[],status:i<3?"running":"ready",runs:runs.slice(0,i),
   repairs:i<3?[]:[{path:'src/A.java',diff:'- return p;\n+ return p / 2;'}],verification:i===3});
 if ((html.match(/class="test-run /g)||[]).length!==i || html.includes("<unsafe>") ||
      (i===3 && !html.includes("return p / 2;"))) throw Error("Incorrect run history");
}
"""
    subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=6,
    )
