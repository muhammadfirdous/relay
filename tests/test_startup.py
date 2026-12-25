"""Exercise emulator discovery, startup and test readiness without a device."""

import asyncio
import time
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from relay import emulator, project_tests, startup
from relay.app import create_app
from relay.workspace import Workspace

NAME = "Pixel_Example"
DEVICE = {"name": NAME, "transport": "8", "serial": "emulator-5556", "api": "35"}
OFF, BOOTING, READY = (None, False), (None, True), (DEVICE, False)


@pytest.fixture
def launch(monkeypatch):
    process = Mock()
    process.poll.return_value = None
    action = Mock(return_value=process)
    monkeypatch.setattr(startup, "launch", action)
    monkeypatch.setattr(startup, "POLL_SECONDS", 0)
    monkeypatch.setattr(startup, "installed", AsyncMock(return_value=[NAME]))
    return action


def ensure(*states):
    probe = AsyncMock(side_effect=states)
    history = []
    device, status = asyncio.run(startup.Starter().ensure(NAME, probe, history.append))
    assert device == DEVICE
    return status, history


def test_start_once_then_wait_for_boot(launch):
    status, history = ensure(OFF, OFF, OFF, BOOTING, READY)
    launch.assert_called_once_with(NAME)
    assert status["mode"] == "started" and history[0] == f"Starting {NAME}…"


def test_already_running_booting_or_race(launch):
    assert ensure(READY)[0]["mode"] == "reused"
    assert ensure(BOOTING, READY)[0]["mode"] == "waited"
    assert ensure(OFF, BOOTING, READY)[0]["mode"] == "waited"
    assert ensure(OFF, READY)[0]["mode"] == "reused"
    launch.assert_not_called()


def test_unavailable_device_and_exit(launch):
    launch.return_value.poll.return_value = 1
    with pytest.raises(ValueError, match="closed before"):
        ensure(OFF, OFF, OFF)
    launch.assert_called_once()
    launch.side_effect = OSError
    with pytest.raises(ValueError, match="Could not start"):
        ensure(OFF, OFF)


def test_timeout_and_cancel_do_not_spawn_duplicates_or_kill_user_devices(
    launch, monkeypatch
):
    async def run():
        starter = startup.Starter()
        monkeypatch.setattr(startup, "BOOT_TIMEOUT", 0.05)
        with pytest.raises(ValueError, match="did not become ready"):
            await starter.ensure(NAME, AsyncMock(return_value=OFF), Mock())
        with pytest.raises(asyncio.CancelledError):
            await starter.ensure(
                NAME, AsyncMock(side_effect=asyncio.CancelledError), Mock()
            )
        _, status = await starter.ensure(
            NAME, AsyncMock(side_effect=[OFF, READY]), Mock()
        )
        assert status["mode"] == "waited"
        launch.assert_called_once_with(NAME)
        launch.return_value.kill.assert_not_called()
        launch.return_value.terminate.assert_not_called()

    asyncio.run(run())


def test_concurrent_previews_share_startup(launch):
    async def run():
        starter = startup.Starter()
        probe = AsyncMock(side_effect=[OFF, OFF, BOOTING, READY, READY])
        first, second = await asyncio.gather(
            *(starter.ensure(NAME, probe, Mock()) for _ in range(2))
        )
        assert [first[1]["mode"], second[1]["mode"]] == ["started", "reused"]
        launch.assert_called_once_with(NAME)

    asyncio.run(run())


def test_discovery_and_launch_only_use_local_sdk(tmp_path, monkeypatch):
    exe = tmp_path / "emulator/emulator"
    exe.parent.mkdir()
    exe.touch(mode=0o700)
    monkeypatch.setenv("ANDROID_HOME", str(tmp_path))
    monkeypatch.setenv("RELAY_API_KEY", "private")
    command = AsyncMock(
        return_value=(0, NAME + "\n../path\n-args\nnot a name\n" + NAME + "\n")
    )
    monkeypatch.setattr(startup, "command", command)
    assert asyncio.run(startup.installed()) == [NAME]
    assert command.call_args.args[0] == [str(exe), "-list-avds"]
    popen = Mock()
    monkeypatch.setattr(startup.subprocess, "Popen", popen)
    startup.launch(NAME)
    assert popen.call_args.args[0] == [
        str(exe),
        "-avd",
        NAME,
        "-no-boot-anim",
        "-no-metrics",
    ]
    assert not popen.call_args.kwargs.get("shell")
    assert "RELAY_API_KEY" not in popen.call_args.kwargs["env"]
    exe.unlink()
    assert asyncio.run(startup.installed()) == []


@pytest.mark.parametrize(
    "name", ["wrong_name", "../test", "-wipe-data", "A\nB", "", "A;ls"]
)
def test_only_exact_installed_names(name, launch):
    with pytest.raises(ValueError, match="installed"):
        asyncio.run(startup.Starter().ensure(name, AsyncMock(return_value=OFF), Mock()))
    launch.assert_not_called()


def test_waits_for_package_manager_and_rejects_duplicates(monkeypatch):
    monkeypatch.setattr(emulator, "devices", AsyncMock(return_value=[DEVICE]))
    adb = AsyncMock(
        side_effect=[
            "running",
            "stopped",
            "",
            "stopped",
            "package:/system/framework/framework-res.apk",
        ]
    )
    monkeypatch.setattr(emulator, "adb", adb)
    assert asyncio.run(emulator.availability(NAME)) == BOOTING
    assert asyncio.run(emulator.availability(NAME)) == BOOTING
    assert asyncio.run(emulator.availability(NAME)) == READY
    assert all(c.args[:3] == ("-t", "8", "shell") for c in adb.call_args_list)
    monkeypatch.setattr(emulator, "devices", AsyncMock(return_value=[DEVICE, DEVICE]))
    with pytest.raises(ValueError, match="More than one"):
        asyncio.run(emulator.availability(NAME))


def test_offline_and_partial_boot_do_not_trigger_second_instance(monkeypatch):
    adb = AsyncMock(
        side_effect=[
            "emulator-5556 offline transport_id:8",
            "emulator-5556 device transport_id:8",
            NAME,
            "1",
            "0",
        ]
    )
    monkeypatch.setattr(emulator, "adb", adb)
    assert asyncio.run(emulator.availability(NAME)) == BOOTING
    assert asyncio.run(emulator.availability(NAME)) == BOOTING


def test_save_stopped_device_without_starting_and_block_failed_boot(
    tmp_path, monkeypatch, launch
):
    root = tmp_path / "repo"
    project_tests.write_tree(
        root,
        {
            "gradle/wrapper/gradle-wrapper.properties": b"Gradle",
            "app/build.gradle": b"android",
            "app/src/main/java/A.java": b"class A { int x=1; }\n",
        },
    )
    workspace = Workspace(root, tmp_path / "private")
    monkeypatch.setattr(emulator, "devices", AsyncMock(return_value=[]))
    launch.return_value.poll.return_value = 1
    with TestClient(
        create_app(workspace),
        base_url="http://localhost",
        headers={"X-Relay": "workspace"},
    ) as c:
        discovery = c.get("/api/testing/emulators").json()
        assert discovery["devices"] == [] and discovery["installed"] == [NAME]
        payload = {"plan": "android", "emulator": NAME}
        assert c.post("/api/testing", json=payload).status_code == 400
        payload["autoStart"] = True
        assert (
            c.post("/api/testing", json={**payload, "emulator": "Unknown"}).status_code
            == 400
        )
        assert c.post("/api/testing", json=payload).json()["device"]["autoStart"]
        assert c.get("/api/state").json()["testing"]["device"]["name"] == NAME
        launch.assert_not_called()
        tid = c.post(
            "/api/edits",
            json={
                "paths": ["app/src/main/java/A.java"],
                "find": "x=1",
                "replacement": "x=2",
            },
        ).json()["id"]
        for _ in range(100):
            t = c.get(f"/api/tasks/{tid}").json()
            if t["status"] != "running":
                break
            time.sleep(0.025)
        assert t["status"] == "blocked" and "closed before" in t["checks"][-1]["detail"]
        assert not t["runs"] and not t["repairs"]
        assert c.post(f"/api/tasks/{tid}/apply").status_code == 409
        launch.assert_called_once_with(NAME)


def test_stopped_avd_starts_through_sdk_process(tmp_path, monkeypatch):
    """Run the real process and polling code against a self-contained SDK fixture."""
    sdk = tmp_path / "Android SDK"
    emulator_path = sdk / "emulator/emulator"
    marker = sdk / "booted"
    emulator_path.parent.mkdir(parents=True)
    emulator_path.write_text("""#!/bin/sh
set -eu
if [ "$1" = '-list-avds' ]; then
    echo Pixel_Example
    exit 0
fi
test "$1" = '-avd' && test "$2" = 'Pixel_Example' || exit 3
echo "$2" >> "$ANDROID_HOME/booted"
""")
    emulator_path.chmod(0o700)
    adb = sdk / "platform-tools/adb"
    adb.parent.mkdir()
    adb.write_text(
        """#!/bin/sh
set -eu
if [ "$1" = 'devices' ]; then
    echo "List of devices attached"
    if [ -f "$ANDROID_HOME/booted" ]; then
        echo 'emulator-5556 device product:pixel transport_id:8'
    fi
    exit 0
fi
test "$1 $2 $3" = '-t 8 shell' || exit 4
case "$4 $5" in
    'getprop ro.boot.qemu.avd_name') echo Pixel_Example ;;
    'getprop ro.kernel.qemu'|'getprop sys.boot_completed') echo 1 ;;
    'getprop ro.build.version.sdk') echo 35 ;;
    'getprop init.svc.bootanim') echo stopped ;;
    'pm path') echo package:/system/framework/framework-res.apk ;;
    *) exit 5 ;;
esac
""".replace("$ANDROID_HOME/booted", '$(dirname "$0")/../booted')
    )
    adb.chmod(0o700)
    monkeypatch.setenv("ANDROID_HOME", str(sdk))
    monkeypatch.setattr(startup, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(startup, "BOOT_TIMEOUT", 5)

    async def run():
        starter = startup.Starter()
        config = {"name": NAME, "autoStart": True}
        first = await emulator.Session.connect(config, starter, Mock())
        assert first.startup["mode"] == "started" and first.device == DEVICE
        second = await emulator.Session.connect(config, starter, Mock())
        assert second.startup["mode"] == "reused" and second.device == DEVICE
        assert marker.read_text().splitlines() == [NAME]

    asyncio.run(run())
