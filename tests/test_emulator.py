"""Run the emulator workflow without requiring Android on the test machine."""

import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from relay import emulator as em
from relay import project_tests as runner
from relay.app import create_app
from relay.workspace import Workspace

PHONE = {"name": "Demo_Pixel", "serial": "emulator-5554", "transport": "6", "api": "35"}
SUITE = "org.example.app.CheckActivity"
CONFIG = {"name": PHONE["name"], "suite": SUITE}
APP = "org.example.app.relaytest"
TEST = APP + ".test"


def transcript(status=0):
    event = f"""INSTRUMENTATION_STATUS: class={SUITE}
INSTRUMENTATION_STATUS: current=1
INSTRUMENTATION_STATUS: numtests=1
INSTRUMENTATION_STATUS: test=checkValue
"""
    stack = (
        r"""INSTRUMENTATION_STATUS: stack=AssertionError
Expected: TextView to match: is "Label\nValue 5"
     Got: view.getText() was "Label\nValue 10"
    at unrelated details
"""
        if status < 0
        else ""
    )
    summary = "OK (1 test)" if status == 0 else "FAILURES!!!"
    return f"""{event}INSTRUMENTATION_STATUS_CODE: 1
{event}{stack}INSTRUMENTATION_STATUS_CODE: {status}
INSTRUMENTATION_RESULT: stream=
{summary}
INSTRUMENTATION_CODE: -1
"""


def test_parse_real_result_protocol():
    passed = em.parse_instrumentation(transcript(), SUITE)
    assert passed["cases"] == [SUITE + ".checkValue"] and passed["failed"] == 0
    fail = em.parse_instrumentation(transcript(-2))
    assert fail["failed"] == 1 and "Expected Value 5 · got Value 10" in fail["detail"]
    assert "unrelated" not in fail["detail"]
    assert em.parse_instrumentation(transcript(-3))["skipped"] == 1


@pytest.mark.parametrize(
    "text",
    [
        "OK (0 tests)\nINSTRUMENTATION_CODE: -1",
        transcript().replace("numtests=1", "numtests=2"),
        transcript().replace("current=1", "current=2"),
        transcript().replace("OK (1 test)", ""),
        transcript().replace("INSTRUMENTATION_CODE: -1", "INSTRUMENTATION_ABORTED"),
        transcript().replace(SUITE, "org.not.Selected"),
    ],
)
def test_incomplete_crashed_or_wrong_suite_is_blocked(text):
    with pytest.raises(ValueError):
        em.parse_instrumentation(text, SUITE)


def test_verifies_both_ids_and_instrumentation_target():
    app = f'A: package="{APP}"'
    test = f'''A: package="{TEST}"
 E: instrumentation (line=9)
   A: android:name(0x01)="{em.RUNNER}"
   A: android:targetPackage(0x02)="{APP}"
'''
    assert em.verify_packages(app, test, ".relaytest") == (APP, TEST)
    for first, last in [
        (app.replace(".relaytest", ""), test),
        (app, test.replace(TEST, "existing.app")),
        (
            app,
            test.replace(
                'targetPackage(0x02)="' + APP, 'targetPackage(0x02)="existing.app'
            ),
        ),
        (app, test.replace(em.RUNNER, "other.Runner")),
    ]:
        with pytest.raises(ValueError):
            em.verify_packages(first, last, ".relaytest")


def test_device_discovery_ignores_hardware_and_offline(monkeypatch):
    async def adb(*args):
        if args[0] == "devices":
            return "phone device transport_id:3\nemulator-5554 device product:demo transport_id:6\nemulator-5556 offline transport_id:8"
        assert args[:2] == ("-t", "6")
        return {
            "ro.kernel.qemu": "1",
            "sys.boot_completed": "1",
            "ro.boot.qemu.avd_name": "Demo_Pixel",
            "ro.build.version.sdk": "35",
        }[args[-1]]

    monkeypatch.setattr(em, "adb", adb)
    assert asyncio.run(em.devices()) == [PHONE]
    for available in ([], [PHONE, PHONE]):
        monkeypatch.setattr(em, "devices", AsyncMock(return_value=available))
        with pytest.raises(ValueError):
            asyncio.run(em.select(PHONE["name"]))


@pytest.fixture
def device(monkeypatch):
    monkeypatch.setattr(em, "select", AsyncMock(return_value=PHONE))
    monkeypatch.setattr(
        em,
        "artifacts",
        AsyncMock(return_value=[(APP, Path("app.apk")), (TEST, Path("test.apk"))]),
    )
    fake = em.Session(PHONE, SUITE)
    return fake


@pytest.mark.parametrize(
    "mode,removals",
    [
        ("success", [TEST, APP]),
        ("failed", [TEST, APP]),
        ("collision", []),
        ("install", [APP]),
        ("crash", [TEST, APP]),
        ("cancel", [TEST, APP]),
        ("cleanup", [TEST, APP]),
    ],
)
def test_cleanup_only_own_packages(device, mode, removals):
    removed = []

    async def call(*args, **kwargs):
        if args[:2] == ("shell", "pm"):
            return "package:" + APP if mode == "collision" else ""
        if args[0] == "install":
            assert "-r" not in args
            if args[-1] == "test.apk" and mode == "install":
                raise ValueError("install failed")
            return "Success"
        if args[0] == "uninstall":
            removed.append(args[1])
            return "Failure" if mode == "cleanup" and args[1] == TEST else "Success"
        assert args[:3] == ("shell", "am", "instrument") and SUITE in args
        if mode == "cancel":
            raise asyncio.CancelledError()
        if mode == "crash":
            return "INSTRUMENTATION_ABORTED"
        return transcript(-2 if mode == "failed" else 0)

    device.call = call
    if mode in ("success", "failed"):
        assert asyncio.run(device.run(Path(".")))["failed"] == int(mode == "failed")
    else:
        with pytest.raises(asyncio.CancelledError if mode == "cancel" else ValueError):
            asyncio.run(device.run(Path(".")))
    assert removed == removals


def test_connection_change_stops_before_install(device, monkeypatch):
    monkeypatch.setattr(
        em, "select", AsyncMock(return_value={**PHONE, "transport": "7"})
    )
    device.call = AsyncMock()
    with pytest.raises(ValueError, match="connection changed"):
        asyncio.run(device.run(Path(".")))
    device.call.assert_not_called()


def test_emulator_needed_before_apply(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    files = {
        "gradle/wrapper/gradle-wrapper.properties": b"Gradle",
        "app/build.gradle": b"android",
        "app/src/main/java/Page.java": b"class Page { int x=1; }\n",
        "app/src/androidTest/java/CheckActivity.java": b"package org.example.app;\npublic class CheckActivity { @Test void checkValue() {} }\n",
    }
    runner.write_tree(root, files)
    workspace = Workspace(root, tmp_path / "data")
    settings = {"plan": "android", "emulator": "Demo_Pixel", "suite": SUITE}
    monkeypatch.setattr(em, "devices", AsyncMock(return_value=[PHONE]))
    monkeypatch.setattr(runner, "prepare", AsyncMock(return_value=([], {})))
    local = {
        "total": 1,
        "failed": 0,
        "skipped": 0,
        "detail": "",
        "ok": True,
        "seconds": 1,
        "cases": ["test_1"],
    }

    async def execute(*_):
        return {**local}

    monkeypatch.setattr(runner, "execute", execute)
    monkeypatch.setattr(
        em.Session,
        "run",
        AsyncMock(
            side_effect=[
                {**em.parse_instrumentation(transcript(i)), "seconds": 2}
                for i in [0, -2, 0, 0]
            ]
        ),
    )
    with TestClient(
        create_app(workspace),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        assert c.get("/api/testing/emulators").json()["classes"] == [SUITE]
        assert (
            c.post(
                "/api/testing", json={**settings, "suite": "org.other.Test"}
            ).status_code
            == 400
        )
        assert c.post("/api/testing", json=settings).json()["device"] == CONFIG

        def preview():
            task_id = c.post(
                "/api/edits",
                json={
                    "paths": ["app/src/main/java/Page.java"],
                    "find": "x=1",
                    "replacement": "x=2",
                },
            ).json()["id"]
            route = "/api/tasks/" + task_id
            for _ in range(100):
                task = c.get(route).json()
                if task["status"] != "running":
                    return route, task
                time.sleep(0.04)
            pytest.fail("No result")

        failed, bad = preview()
        assert bad["status"] == "blocked" and bad["runs"][1]["emulator"]["failed"] == 1
        assert c.post(failed + "/apply").status_code == 409
        route, good = preview()
        assert good["status"] == "ready" and good["verification"]["device"] == CONFIG
        assert good["runs"][-1]["total"] == 2
        assert c.post("/api/testing", json={**settings, "suite": ""}).is_success
        assert c.post(route + "/apply").status_code == 409
        monkeypatch.setattr(em, "devices", AsyncMock(return_value=[]))
        route, missing = preview()
        assert missing["status"] == "blocked" and not missing["runs"]
        assert c.post(route + "/apply").status_code == 409
        assert "x=1" in workspace.read("app/src/main/java/Page.java")
