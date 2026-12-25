"""Real command execution, bounded recovery and rollback of a rejected Android candidate."""

import asyncio
import json
import time
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from relay import commands, interaction, recovery, verification
from relay import project_tests as runner
from relay.app import create_app
from relay.workspace import Workspace

ORIGINAL = "def twice(x):\n    return 2*x\n"
BROKEN = "    return int(x) * 2"
CORRECT = "    return x + x"
CONFIG = {
    "plan": "commands",
    "testCommand": "python3 check.py",
    "verifyCommand": "python3 verify.py",
    "autoRepair": True,
}


class Model:
    available = True
    name = "Test model"
    endpoint = ""

    def __init__(self):
        self.prompts = []
        self.answers = [CORRECT]

    async def ask(self, role, prompt, limit, schema=None):
        if role == "reviewer":
            return json.dumps({"ok": True, "review": "OK"})
        if "edits" in schema["properties"]:
            return json.dumps(
                {
                    "edits": [
                        {"action": "replace", "line": 2, "through": 2, "code": BROKEN}
                    ]
                }
            )
        self.prompts.append(prompt)
        return json.dumps({"code": self.answers.pop(0)})


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "lib"
    root.mkdir()
    (root / "mathlib.py").write_text(ORIGINAL)
    (root / "check.py").write_text("""import os
from mathlib import twice
assert "RELAY_API_KEY" not in os.environ
assert twice(2)==4
open('side_effect','w').close()
""")
    (root / "verify.py").write_text("""import os
from mathlib import twice
assert not os.path.exists("side_effect")
assert twice(1.5)==3,"incorrect fractional result"
""")
    monkeypatch.setenv("RELAY_API_KEY", "do-not-inherit")
    w = Workspace(root, tmp_path / "store")
    model = Model()
    with TestClient(
        create_app(w, model),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        assert c.post("/api/testing", json=CONFIG).status_code == 200
        yield c, w, model
    assert not (root / "side_effect").exists()


def poll(c, route):
    for _ in range(600):
        t = c.get(route).raise_for_status().json()
        if (
            t["status"] != "running"
            and t.get("deployment", {}).get("status") != "running"
        ):
            return t
        time.sleep(0.015)
    pytest.fail("verification timed out")


def start(c, literal=False):
    params = {"paths": ["mathlib.py"], "request": "Refactor twice"}
    if literal:
        params.update(find="    return 2*x", replacement=BROKEN)
    route = (
        "/api/tasks/"
        + c.post("/api/edits", json=params).raise_for_status().json()["id"]
    )
    assert poll(c, route)["status"] == "ready"
    return route


def test_fresh_copy_after_apply_repair_undo_reapply(project):
    c, w, m = project
    route = start(c)
    assert not m.prompts and w.read("mathlib.py") == ORIGINAL
    before_tests = w.read("verify.py")
    c.post(route + "/apply").raise_for_status()
    result = poll(c, route)
    d = result["deployment"]
    assert d["status"] == "verified" and d["repaired"]
    assert not d["verificationRun"]["ok"] and len(m.prompts) == 1
    assert "incorrect fractional result" in m.prompts[0]
    attempt = d["recovery"]["attempts"][0]
    assert attempt["test"]["ok"] and attempt["verify"]["ok"]
    assert CORRECT in w.read("mathlib.py") and w.read("verify.py") == before_tests
    assert result["verification"]["tested"] == runner.digest(
        runner.snapshot(w, "commands")
    )
    patch = c.get(route + "/patch").text
    assert CORRECT in patch and BROKEN not in patch
    c.post(route + "/undo").raise_for_status()
    assert w.read("mathlib.py") == ORIGINAL
    c.post(route + "/apply").raise_for_status()
    assert poll(c, route)["deployment"]["status"] == "verified"
    assert len(m.prompts) == 1


def test_exhausted_attempts_leave_approved_source_and_allow_retry(project):
    c, w, m = project
    m.answers = ["    return 0", "    return round(x) * 2"]
    route = start(c)
    c.post(route + "/apply").raise_for_status()
    d = poll(c, route)["deployment"]
    assert d["status"] == "failed" and len(m.prompts) == 2
    assert not d["recovery"]["attempts"][0]["test"]["ok"]
    assert not d["recovery"]["attempts"][1]["verify"]["ok"]
    assert BROKEN in w.read("mathlib.py")
    m.answers = [CORRECT]
    c.post(route + "/retry-deploy").raise_for_status()
    assert poll(c, route)["deployment"]["repaired"]


@pytest.mark.parametrize("literal", [True, False])
def test_exact_or_disabled_never_auto_write(project, literal):
    c, w, m = project
    if not literal:
        c.post("/api/testing", json={**CONFIG, "autoRepair": False}).raise_for_status()
    route = start(c, literal)
    c.post(route + "/apply").raise_for_status()
    assert poll(c, route)["deployment"]["status"] == "failed"
    assert not m.prompts and BROKEN in w.read("mathlib.py")


def test_changed_command_plan_invalidates_approval(project):
    c, w, _m = project
    route = start(c)
    c.post(
        "/api/testing", json={**CONFIG, "verifyCommand": "python3 check.py"}
    ).raise_for_status()
    assert c.post(route + "/apply").status_code == 409
    assert w.read("mathlib.py") == ORIGINAL


def test_changes_during_verification_are_never_overwritten(project, monkeypatch):
    c, w, _m = project
    route = start(c)
    run = recovery.run_command

    async def changed(config, phase, files):
        value = await run(config, phase, files)
        if phase == "verify" and value["ok"]:
            (w.root / "mathlib.py").write_text("# concurrent edit\n")
        return value

    monkeypatch.setattr(recovery, "run_command", changed)
    c.post(route + "/apply").raise_for_status()
    d = poll(c, route)["deployment"]
    assert d["status"] == "failed" and "changed" in d["message"]
    assert w.read("mathlib.py") == "# concurrent edit\n"


@pytest.mark.parametrize(
    "cmd",
    [
        "python3 -c 'pass'",
        "/usr/bin/ruby file.rb",
        "x | y",
        "node a; true",
        "node $(cmd)",
        "no_such_interpreter_relay xxx",
        "",
    ],
)
def test_reject_unsupported_command(cmd):
    with pytest.raises(ValueError):
        commands.parse(cmd)


@pytest.mark.parametrize(
    "path",
    [
        "tests/check.rs",
        "src/x.spec.js",
        "lib/PriceTest.java",
        "order_test.go",
        "spec/service_spec.rb",
        "verify.py",
        "check.py",
        "package.json",
    ],
)
def test_protect_non_application_code(path):
    config = commands.settings(CONFIG["testCommand"], CONFIG["verifyCommand"], True)
    assert not verification.production(path, "commands", config)


def test_post_failure_is_not_a_repair_signal_for_device_errors(monkeypatch):
    s = Mock()
    s.device = {"name": "Pixel"}
    monkeypatch.setattr(
        interaction.emulator, "select", AsyncMock(return_value=s.device)
    )
    monkeypatch.setattr(
        interaction, "perform", AsyncMock(side_effect=ValueError("lost focus"))
    )
    p = Mock()
    with pytest.raises(ValueError, match="lost focus"):
        asyncio.run(
            interaction.run(
                s,
                "org.example.app",
                [{"id": "area", "action": "text", "value": "27"}],
                {},
                p,
            )
        )
    assert not p.call_args_list[0].kwargs["interaction"].get("assertionFailed")


def test_android_candidate_restores_approved_app_on_failure(monkeypatch):
    task = {
        "deployment": {
            "applicationId": "org.example.app",
            "interaction": {"steps": [{"id": "a", "action": "visible", "value": ""}]},
        }
    }
    config = {"postLaunch": [{"id": "a", "action": "visible", "value": ""}]}
    fix = recovery.AndroidRepair(None, task, config, None, None)

    async def invalid(*args):
        fix.changed = True
        raise ValueError("candidate failed")

    monkeypatch.setattr(fix, "loop", invalid)
    install = AsyncMock()
    monkeypatch.setattr(recovery.deployment, "install", install)
    with pytest.raises(ValueError, match="candidate failed"):
        asyncio.run(
            fix.recover(
                "Wrong value", Mock(), {}, "approved.apk", "app/main", Mock(), Mock()
            )
        )
    assert (
        install.await_args.args[2] == "approved.apk" and task["deployment"]["restored"]
    )


def test_repair_cannot_redefine_expected_label():
    plan = [{"action": "text", "id": "label", "value": "@string/label"}]
    cfg = {"postLaunch": plan}
    fix = recovery.AndroidRepair(None, {"deployment": {}}, cfg, None, None)
    fix.steps = [{**plan[0], "value": "Correct"}]
    files = {
        "app/src/main/res/values/strings.xml": b'<resources><string name="label">Wrong</string></resources>'
    }
    with pytest.raises(recovery.Rejected, match="expected labels"):
        asyncio.run(fix.validate(files, {}, Mock(), Mock()))


def test_deletion_never_authorizes_rewriting_next_unchanged_line():
    assert verification.changed_lines("x\ny\nz\n", "x\nz\n", post=True) == set()
    assert verification.changed_lines("x\ny\nz\n", "X\nz\n", post=True) == {1}
