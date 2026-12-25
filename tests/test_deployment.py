"""Deployment must use tested inputs and keep approval separate from installation."""

import asyncio
import json
import threading
import time
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from relay import deployment as dep
from relay import emulator as em
from relay import project_tests as runner
from relay.app import create_app
from relay.edits import new_edit
from relay.workspace import Workspace

PHONE = {"name": "Demo_Pixel", "serial": "emulator-5554", "transport": "6", "api": "35"}
CONFIG = {"name": PHONE["name"], "suite": "", "deploy": True}
APP = "org.example.rectangle"
COMPONENT = APP + "/org.example.MainActivity"
BADGE = f"""package: name='{APP}' versionCode='2'
application-debuggable
launchable-activity: name='org.example.MainActivity' label='Calculator'"""
SOURCE = "app/src/main/java/Main.java"


@pytest.fixture
def preview(tmp_path):
    root = tmp_path / "repo"
    runner.write_tree(
        root,
        {
            "gradle/wrapper/gradle-wrapper.properties": b"gradle",
            "app/build.gradle": b"android",
            SOURCE: b"class Main {}",
        },
    )
    w = Workspace(root, tmp_path / "data")
    runner.configure(w, "android", CONFIG)
    files = runner.snapshot(w, "android")
    task = new_edit([SOURCE], "Add comment")
    task.update(
        status="ready",
        testPlan="android",
        testDevice=CONFIG,
        before={SOURCE: w.read(SOURCE)},
        after={SOURCE: "// Updated\nclass Main {}"},
        runs=[{"ok": True, "emulator": {"total": 1, "applicationId": APP}}],
    )
    task["verification"] = {
        "device": CONFIG,
        "applicationId": APP,
        "plan": "android",
        "source": runner.digest(files),
        "tested": runner.digest(runner.candidate(files, task)),
    }
    w.save(task)
    return w, task


def client(w):
    return TestClient(
        create_app(w), base_url="http://localhost", headers={"X-Relay": "workspace"}
    )


def result(c, route):
    for _ in range(250):
        task = c.get(route).raise_for_status().json()
        if task["deployment"]["status"] != "running":
            return task
        time.sleep(0.02)
    pytest.fail("Deployment did not finish")


def test_apk_must_be_single_debug_build_for_tested_package(tmp_path):
    apk = tmp_path.resolve() / "app-debug.apk"
    apk.touch()
    meta = apk.parent / "output-metadata.json"
    single = {"outputFile": apk.name, "type": "SINGLE", "filters": []}
    data = {"applicationId": APP, "variantName": "debug", "elements": [single]}
    meta.write_text(json.dumps(data))
    dep.validate_apk(apk, APP)
    for patch in [
        {"applicationId": APP + ".test"},
        {"variantName": "release"},
        {"elements": [single, single]},
        {"elements": [{**single, "outputFile": "test.apk"}]},
    ]:
        meta.write_text(json.dumps({**data, **patch}))
        with pytest.raises(ValueError):
            dep.validate_apk(apk, APP)
    assert dep.launcher(BADGE, APP) == COMPONENT
    for bad in [
        BADGE.replace(APP, "another.app"),
        BADGE.replace("application-debuggable", ""),
        BADGE.replace("launchable-activity", "activity"),
        BADGE + "\ninstrumentation: name='test'",
    ]:
        with pytest.raises(ValueError):
            dep.launcher(bad, APP)


def test_rejects_missing_proof_and_changed_device(preview):
    w, t = preview
    assert dep.target(w, t) == (CONFIG, APP)
    for patch in [
        {"verification": {**t["verification"], "applicationId": None}},
        {"runs": [{"ok": True}]},
        {"runs": [{"ok": False, "emulator": {"total": 1}}]},
    ]:
        with pytest.raises(ValueError):
            dep.target(w, {**t, **patch})
    runner.configure(w, "android", {**CONFIG, "name": "Another"})
    with pytest.raises(ValueError):
        dep.target(w, t)


def test_deploy_opt_in_and_stale_approval(preview, monkeypatch):
    w, t = preview
    route = "/api/tasks/" + t["id"]
    deploy = AsyncMock()
    monkeypatch.setattr(dep, "run", deploy)
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    with client(w) as c:
        assert c.get("/api/state").json()["deploymentSupported"]
        assert (
            c.post(
                "/api/testing", json={"plan": "android", "deploy": "yes"}
            ).status_code
            == 422
        )
        t["verification"].pop("applicationId")
        w.save(t)
        assert c.post(route + "/apply").status_code == 409
        assert w.read(SOURCE) == t["before"][SOURCE]
        config = c.post(
            "/api/testing", json={"plan": "android", "emulator": PHONE["name"]}
        ).json()
        assert not config["device"].get("deploy")
        assert c.post(route + "/apply").json() == {"status": "applied"}
        assert w.read(SOURCE) == t["after"][SOURCE]
    deploy.assert_not_awaited()


def test_approved_apply_failure_then_retry_and_undo(preview, monkeypatch):
    w, t = preview
    route = "/api/tasks/" + t["id"]
    building = threading.Event()
    release = threading.Event()

    async def build(root, files, app):
        assert w.read(SOURCE) == t["after"][SOURCE]
        assert files[SOURCE] == w.read(SOURCE).encode()
        assert app == APP
        if not building.is_set():
            building.set()
            assert await asyncio.to_thread(release.wait, 5)
            raise ValueError("Build failed")
        return root / "app-debug.apk", COMPONENT

    monkeypatch.setattr(dep, "build", build)
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    install = AsyncMock()
    monkeypatch.setattr(dep, "install", install)
    with client(w) as c:
        assert c.get(route).json()["status"] == "ready"
        assert not building.is_set()
        assert c.post(route + "/retry-deploy").status_code == 409
        assert c.post(route + "/apply").json()["deployment"]["status"] == "running"
        assert building.wait(2)
        assert c.post(route + "/undo").status_code == 409
        assert c.post("/api/testing", json={"plan": ""}).status_code == 409
        release.set()
        first = result(c, route)
        assert (
            first["status"] == "applied" and first["deployment"]["status"] == "failed"
        )
        assert first["deployment"]["message"] == "Build failed"
        install.assert_not_awaited()
        assert c.post(route + "/apply").status_code == 409
        other = w.root / "app/build.gradle"
        orig = other.read_bytes()
        other.write_bytes(b"changed")
        assert c.post(route + "/retry-deploy").status_code == 409
        other.write_bytes(orig)
        assert c.post(route + "/retry-deploy").status_code == 200
        assert result(c, route)["deployment"]["status"] == "launched"
        install.assert_awaited_once()
        assert c.post(route + "/undo").json()["status"] == "ready"
        assert w.read(SOURCE) == t["before"][SOURCE] and "deployment" not in w.task(
            t["id"]
        )


def test_project_changed_during_build_never_installs(preview, monkeypatch):
    w, t = preview

    async def build(root, files, app):
        (w.root / SOURCE).write_text("changed")
        return root / "app-debug.apk", COMPONENT

    monkeypatch.setattr(dep, "build", build)
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    install = AsyncMock()
    monkeypatch.setattr(dep, "install", install)
    route = "/api/tasks/" + t["id"]
    with client(w) as c:
        assert c.post(route + "/apply").status_code == 200
        assert "source or tests changed" in result(c, route)["deployment"]["message"]
    install.assert_not_awaited()


@pytest.mark.parametrize("updating", [False, True])
def test_install_then_open_on_same_transport(monkeypatch, updating):
    session = em.Session(PHONE, "")
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    output = [f"package:{APP}", "  flags=[ DEBUGGABLE HAS_CODE ]"] if updating else [""]
    adb = AsyncMock(
        side_effect=[
            *output,
            "Success",
            "Status: ok",
            f"topResumedActivity=ActivityRecord{{abcdef u0 {APP}/.MainActivity t2}}",
        ]
    )
    monkeypatch.setattr(em, "adb", adb)
    monkeypatch.setattr(dep.asyncio, "sleep", AsyncMock())
    asyncio.run(dep.install(session, APP, "app.apk", COMPONENT, Mock()))
    calls = [c.args for c in adb.await_args_list]
    assert all(a[:2] == ("-t", "6") for a in calls)
    assert calls[-3][2:] == ("install", *(["-r"] if updating else []), "-t", "app.apk")
    assert calls[-2][2:6] == ("shell", "am", "start", "-W")
    assert calls[-2][-1] == COMPONENT


@pytest.mark.parametrize(
    ("responses", "message"),
    [
        (["flags=[ HAS_CODE ]"], "debug app"),
        (
            ["flags=[ DEBUGGABLE ]", ValueError("INSTALL_FAILED_UPDATE_INCOMPATIBLE")],
            "signature",
        ),
        (["flags=[ DEBUGGABLE ]", "Success", "Status: timeout"], "launch"),
        (
            ["flags=[ DEBUGGABLE ]", "Success", "Status: ok"]
            + [f"topResumedActivity=ActivityRecord{{abcd u0 {APP}.other/.Main}}"] * 10,
            "foreground",
        ),
    ],
)
def test_no_uninstall_or_false_success(monkeypatch, responses, message):
    session = em.Session(PHONE, "")
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    monkeypatch.setattr(dep.asyncio, "sleep", AsyncMock())
    session.call = AsyncMock(side_effect=[f"package:{APP}", *responses])
    with pytest.raises(ValueError, match=message):
        asyncio.run(dep.install(session, APP, "app.apk", COMPONENT, Mock()))
    assert all("uninstall" not in c.args for c in session.call.await_args_list)


def test_reconnected_transport_is_blocked(monkeypatch):
    session = em.Session(PHONE, "")
    monkeypatch.setattr(
        em, "select", AsyncMock(return_value={**PHONE, "transport": "7"})
    )
    session.call = AsyncMock()
    with pytest.raises(ValueError, match="emulator changed"):
        asyncio.run(dep.install(session, APP, "app.apk", COMPONENT, Mock()))
    session.call.assert_not_awaited()


def test_post_launch_after_apply_then_retry_and_rerun(preview, monkeypatch):
    w, t = preview
    route = "/api/tasks/" + t["id"]
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    monkeypatch.setattr(dep, "build", AsyncMock(return_value=("debug.apk", COMPONENT)))
    order = []

    async def install(session, app, apk, component, progress):
        assert w.read(SOURCE) == t["after"][SOURCE]
        progress("Launching", installed=True)
        order.append("launch")

    async def check(session, app, step):
        assert order[-1] == "launch"
        order.append("inspect")
        if len(order) == 2:
            raise ValueError("Wrong result")

    monkeypatch.setattr(dep, "install", install)
    monkeypatch.setattr(dep.interaction, "perform", check)
    monkeypatch.setattr(dep.interaction, "focus", AsyncMock())
    settings = {
        "plan": "android",
        "emulator": PHONE["name"],
        "deploy": True,
        "postLaunch": [{"action": "text", "id": "result", "value": "42"}],
    }
    with client(w) as c:
        assert c.get("/api/state").json()["postLaunchSupported"]
        assert (
            c.post("/api/testing", json={**settings, "deploy": False}).status_code
            == 400
        )
        assert (
            c.post(
                "/api/testing",
                json={
                    **settings,
                    "postLaunch": [{"action": "tap", "id": "test", "value": ""}],
                },
            ).status_code
            == 400
        )
        config = c.post("/api/testing", json=settings).raise_for_status().json()
        assert config["device"]["postLaunch"] == settings["postLaunch"]
        assert c.post(route + "/verify-app").status_code == 409 and not order
        assert c.post(route + "/apply").status_code == 200
        task = result(c, route)
        d = task["deployment"]
        assert task["status"] == "applied" and d["status"] == "failed" and d["launched"]
        assert d["interaction"]["status"] == "failed" and "Wrong result" in d["message"]
        assert c.post(route + "/retry-deploy").status_code == 200
        assert result(c, route)["deployment"]["interaction"]["status"] == "passed"
        assert c.post(route + "/verify-app").status_code == 200
        assert result(c, route)["deployment"]["interaction"]["passed"] == 1
        (w.root / SOURCE).write_text("manual edit")
        assert c.post(route + "/verify-app").status_code == 409
        assert order == ["launch", "inspect"] * 3
