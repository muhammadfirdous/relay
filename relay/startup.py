"""Start an installed Android virtual device and wait for it to accept tests."""

import asyncio
import os
import re
import subprocess
import time
from pathlib import Path

from .project_tests import command, sdk_root

AVD_NAME = r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,159}"
BOOT_TIMEOUT = 180
POLL_SECONDS = 1.5


def executable():
    return sdk_root() / "emulator" / "emulator"


def environment():
    # Emulator needs the user's AVD configuration and desktop session. Never pass
    # model credentials, build scripts or the working directory of a repository.
    keep = (
        "HOME",
        "USER",
        "LOGNAME",
        "TMPDIR",
        "LANG",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "XAUTHORITY",
        "ANDROID_AVD_HOME",
        "ANDROID_USER_HOME",
        "ANDROID_EMULATOR_HOME",
    )
    return {
        **{k: os.environ[k] for k in keep if k in os.environ},
        "PATH": str(sdk_root() / "platform-tools") + os.pathsep + os.defpath,
        "ANDROID_HOME": str(sdk_root()),
        "ANDROID_SDK_ROOT": str(sdk_root()),
    }


async def installed():
    path = executable()
    if not path.is_file() or not os.access(path, os.X_OK):
        return []
    code, text = await command(
        [str(path), "-list-avds"], Path.home(), environment(), 12
    )
    if code:
        raise ValueError(
            "Could not list virtual devices. Check Android Studio Device Manager."
        )
    return sorted(
        {n.strip() for n in text.splitlines() if re.fullmatch(AVD_NAME, n.strip())}
    )


async def validate(name):
    if not re.fullmatch(AVD_NAME, name) or name not in await installed():
        raise ValueError(
            "Choose an installed virtual device. Check Android Studio Device Manager and the SDK emulator."
        )


def launch(name):
    # The device belongs to the user after startup and can outlive this preview.
    # Use a fixed executable and argv, never shell interpolation or destructive flags.
    return subprocess.Popen(
        [str(executable()), "-avd", name, "-no-boot-anim", "-no-metrics"],
        cwd=Path.home(),
        env=environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


class Starter:
    """One per Relay server. A cancelled preview must not start another copy on retry."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.processes = {}

    async def ensure(self, name, inspect, progress):
        async with self.lock:
            start = time.monotonic()
            try:
                async with asyncio.timeout(BOOT_TIMEOUT):
                    return await self._ready(name, inspect, progress, start)
            except TimeoutError as exc:
                raise ValueError(
                    f"{name} did not become ready within {BOOT_TIMEOUT} seconds. Check Device Manager and retry."
                ) from exc

    async def _ready(self, name, inspect, progress, start):
        for key, child in list(self.processes.items()):
            if child.poll() is not None:
                self.processes.pop(key)
        child = self.processes.get(name)
        mode = "reused"
        validated = False
        while True:
            device, booting = await inspect(name)
            if device:
                return device, {
                    "mode": mode,
                    "seconds": round(time.monotonic() - start, 1),
                }
            if child and child.poll() is not None:
                self.processes.pop(name, None)
                if not booting:
                    raise ValueError(
                        f"Android Emulator closed before {name} was ready. Open it in Device Manager to check the system image and hardware acceleration."
                    )
                child = None
            if not child and not booting:
                if mode == "started":
                    raise ValueError(
                        f"Lost the emulator connection while starting {name}. Check Device Manager and retry."
                    )
                if not validated:
                    await validate(name)
                    validated = True
                    # Device Manager might have begun starting this AVD during discovery.
                    continue
                progress(f"Starting {name}…")
                try:
                    child = launch(name)
                except OSError as exc:
                    raise ValueError(
                        f"Could not start {name}. Check the Android SDK emulator."
                    ) from exc
                self.processes[name] = child
                mode = "started"
            elif mode == "reused":
                mode = "waited"
            seconds = int(time.monotonic() - start)
            message = f"Waiting for {name} to boot · {seconds}s of {BOOT_TIMEOUT}s"
            progress(message)
            await asyncio.sleep(POLL_SECONDS)
