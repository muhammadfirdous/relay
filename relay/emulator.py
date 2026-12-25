"""Run Android instrumentation on one opted-in local AVD using disposable packages."""

import asyncio
import os
import re
import secrets
import time
from pathlib import Path

from .project_tests import command, sdk_root
from .startup import AVD_NAME

IDENTIFIER = r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+"
RUNNER = "androidx.test.runner.AndroidJUnitRunner"


def test_classes(workspace):
    """Only offer actual test sources, never arbitrary arguments to am instrument."""
    result = set()
    for name in workspace.files():
        if not name.startswith("app/src/androidTest/") or not name.endswith(
            (".java", ".kt")
        ):
            continue
        body = workspace.read(name)
        package = re.search(r"(?m)^\s*package\s+([\w.]+)", body)
        if not package or not re.search(r"@(?:org\.junit\.)?Test\b", body):
            continue
        for match in re.finditer(
            r"(?m)^\s*(?:public\s+)?(?:final\s+)?class\s+(\w+)", body
        ):
            cls = f"{package[1]}.{match[1]}"
            if re.fullmatch(IDENTIFIER, cls):
                result.add(cls)
    return sorted(result)


async def sdk_command(argv, timeout=12, limit=64000):
    env = {"HOME": str(Path.home()), "PATH": os.defpath, "LANG": "en_US.UTF-8"}
    code, out = await command(argv, Path.home(), env, timeout, output_limit=limit)
    if code:
        raise ValueError(f"Android tool failed. {out.strip()[-320:]}")
    return out.strip()


async def adb(*args, timeout=12, limit=64000):
    binary = sdk_root() / "platform-tools/adb"
    if not binary.is_file():
        raise ValueError("Install Android SDK platform-tools and set ANDROID_HOME.")
    return await sdk_command([str(binary), *args], timeout, limit)


async def devices(pending=None):
    """Select local emulators only. A transport ID pins subsequent calls to one connection."""
    lines = (await adb("devices", "-l")).splitlines()
    ready = []
    for line in lines:
        match = re.fullmatch(
            r"(emulator-\d+)\s+device\s+.*\btransport_id:(\d+)\s*", line
        )
        if not match:
            if pending is not None and re.match(r"emulator-\d+\s+", line):
                pending.append(None)
            continue
        serial, transport = match.groups()

        async def prop(key, tid=transport):
            return await adb("-t", tid, "shell", "getprop", key)

        name = None
        try:
            name = await prop("ro.boot.qemu.avd_name") or None
            if (
                not name
                or not re.fullmatch(AVD_NAME, name)
                or await prop("ro.kernel.qemu") != "1"
                or await prop("sys.boot_completed") != "1"
            ):
                if pending is not None:
                    pending.append(name)
                continue
            ready.append(
                {
                    "name": name,
                    "serial": serial,
                    "transport": transport,
                    "api": await prop("ro.build.version.sdk"),
                }
            )
        except ValueError:
            if pending is not None:
                pending.append(name)
    return ready


async def availability(name):
    """Identify an in-flight boot before deciding whether a launch is safe."""
    pending = []
    matches = [d for d in await devices(pending) if d["name"] == name]
    if len(matches) + pending.count(name) > 1:
        raise ValueError(
            f"More than one {name} emulator is connected. Keep only one and retry."
        )
    if not matches:
        return None, name in pending or None in pending
    device = matches[0]
    pin = ("-t", device["transport"], "shell")
    try:
        if await adb(*pin, "getprop", "init.svc.bootanim") in ("running", "restarting"):
            return None, True
        if not (await adb(*pin, "pm", "path", "android")).startswith("package:"):
            return None, True
    except ValueError:
        return None, True
    return device, False


async def select(name):
    matches = [d for d in await devices() if d["name"] == name]
    if len(matches) != 1:
        raise ValueError(
            f"Start exactly one {name} emulator in Android Studio, wait for it to boot, then retry."
        )
    return matches[0]


def display_failure(stack):
    """Extract the changed Espresso text, dropping view trees and framework stacks."""
    expected = re.search(r'Expected: .*?match: is "([^\n"]*)"', stack)
    actual = re.search(r'Got: view\.getText\(\) was "([^\n"]*)"', stack)
    if expected and actual:
        a, b = (x[1].split(r"\n") for x in (expected, actual))
        if len(a) == len(b):
            pairs = [
                f"Expected {l} · got {r}" for l, r in zip(a, b, strict=True) if l != r
            ]
            if pairs:
                return "\n".join(pairs)[:420]
        return f"Expected {expected[1]} · got {actual[1]}"[:420]
    return stack.strip().split("\n\tat ")[0][:420] or "No assertion message."


def parse_instrumentation(raw, suite=""):
    """am instrument can exit successfully even when assertions fail or a run aborts."""
    text = raw.replace("\r", "")
    if not re.search(r"(?m)^INSTRUMENTATION_CODE: -1\s*\Z", text) or re.search(
        r"(?m)^INSTRUMENTATION_(?:FAILED|ABORTED|RESULT: shortMsg=)", text
    ):
        raise ValueError(
            "Android instrumentation did not finish normally. " + text[-260:]
        )
    expected = None
    names, failures, skips = [], [], []
    started, seen = set(), set()
    for part, code in re.findall(
        r"(?ms)(^INSTRUMENTATION_STATUS: .*?)^INSTRUMENTATION_STATUS_CODE: (-?\d+)\s*$",
        text,
    ):
        fields = dict(re.findall(r"(?m)^INSTRUMENTATION_STATUS: (\w+)=(.*)$", part))
        if not all(fields.get(k) for k in ("class", "test", "numtests", "current")):
            raise ValueError("Incomplete Android test result.")
        if suite and fields["class"] != suite:
            raise ValueError("The runner reported a different test class.")
        count = int(fields["numtests"])
        if expected is not None and expected != count:
            raise ValueError("The emulator test count changed during the run.")
        expected = count
        name = f"{fields['class']}.{fields['test']}"
        key = (fields["current"], name)
        if code == "1":
            index = int(fields["current"])
            if not 1 <= index <= count or index in seen:
                raise ValueError("Invalid or duplicate instrumentation event.")
            seen.add(index)
            started.add(key)
            continue
        if key not in started or code not in ("0", "-1", "-2", "-3", "-4"):
            raise ValueError("Unexpected Android test result.")
        started.remove(key)
        names.append(name)
        if code in ("-1", "-2"):
            stack = re.search(
                r"(?ms)^INSTRUMENTATION_STATUS: stack=(.*?)(?=^INSTRUMENTATION_STATUS: |\Z)",
                part,
            )
            failures.append((name, display_failure(stack[1] if stack else "")))
        elif code != "0":
            skips.append(name)
    if not names or started or len(names) != expected:
        raise ValueError(
            "No complete emulator test suite was reported. Check the runner and selected class."
        )
    if (
        not failures
        and not skips
        and not re.search(rf"(?m)^OK \({len(names)} tests?\)\s*$", text)
    ):
        raise ValueError("The emulator did not confirm that all tests passed.")
    return {
        "total": len(names),
        "failed": len(failures),
        "skipped": len(skips),
        "cases": names,
        "detail": "\n".join(
            [f"{name}\n{message}" for name, message in failures[:3]]
            + [f"Skipped {name}" for name in skips[:3]]
        )[:1600],
    }


def manifest(text):
    pkg = re.search(r'(?m)^\s*A: package="([^"]+)"', text)
    if not pkg or not re.fullmatch(IDENTIFIER, pkg[1]):
        raise ValueError("Could not verify the Android package name.")
    return pkg[1]


def verify_packages(app_xml, test_xml, suffix):
    app, test = manifest(app_xml), manifest(test_xml)
    if not app.endswith(suffix) or test != app + ".test":
        raise ValueError(
            "Both APKs must have disposable application IDs. No installation attempted."
        )
    instrumentation = re.findall(
        r"(?ms)^\s*E: instrumentation .*?(?=^\s*E: |\Z)", test_xml
    )
    if len(instrumentation) != 1:
        raise ValueError("Expected one Android test runner.")

    def attribute(key):
        match = re.search(
            r"A: android:" + key + r'(?:\(\w+\))?="([^"]+)"', instrumentation[0]
        )
        return match[1] if match else ""

    if attribute("targetPackage") != app or attribute("name") != RUNNER:
        raise ValueError(
            "The test APK must target the temporary app with AndroidJUnitRunner."
        )
    return app, test


def aapt_tool():
    tools = [
        p
        for p in (sdk_root() / "build-tools").glob("*/aapt")
        if re.fullmatch(r"[\d.]+", p.parent.name)
    ]
    if not tools:
        raise ValueError("Install Android SDK Build Tools with aapt.")
    return max(tools, key=lambda p: tuple(map(int, p.parent.name.split("."))))


async def artifacts(root, suffix):
    aapt = aapt_tool()
    output = root / "app/build/outputs/apk"
    paths = [
        output / "debug/app-debug.apk",
        output / "androidTest/debug/app-debug-androidTest.apk",
    ]
    if any(not p.is_file() or p.resolve() != p for p in paths):
        raise ValueError("Expected one debug APK and one Android test APK.")
    manifests = [
        await sdk_command(
            [str(aapt), "dump", "xmltree", str(p), "AndroidManifest.xml"],
            limit=1_000_000,
        )
        for p in paths
    ]
    return list(zip(verify_packages(*manifests, suffix), paths, strict=True))


class Session:
    def __init__(self, device, suite):
        self.device = device
        self.suite = suite
        self.suffix = ".relay" + secrets.token_hex(8)

    @classmethod
    async def connect(cls, config, starter, progress):
        suite = config.get("suite", "")
        if suite and not re.fullmatch(IDENTIFIER, suite):
            raise ValueError("Invalid test class.")
        name = config["name"]
        if config.get("autoStart"):
            device, startup = await starter.ensure(name, availability, progress)
        else:
            device, startup = await select(name), {"mode": "reused"}
        session = cls(device, suite)
        session.startup = {**startup, "serial": device["serial"], "api": device["api"]}
        return session

    def setup(self, root, context):
        init = root / "relay-emulator.gradle"
        init.write_text(
            """allprojects { project ->
    project.plugins.withId("com.android.application") {
        project.androidComponents.finalizeDsl { ext ->
            ext.buildTypes.debug.applicationIdSuffix = (ext.buildTypes.debug.applicationIdSuffix ?: "") + "SUFFIX"
        }
    }
}
""".replace("SUFFIX", self.suffix)
        )
        args, env = context
        return [*args, "-I", str(init)], env

    async def call(self, *args, **kwargs):
        return await adb("-t", self.device["transport"], *args, **kwargs)

    async def packages(self, app):
        lines = (
            await self.call("shell", "pm", "list", "packages", "-u", app)
        ).splitlines()
        if any(not line.startswith("package:") for line in lines):
            raise ValueError("Could not check installed packages.")
        return {line.removeprefix("package:") for line in lines}

    async def install(self, pair, installed):
        package, path = pair
        output = await self.call("install", "-t", str(path), timeout=60)
        if "Success" not in output.splitlines():
            raise ValueError("Could not install the temporary APK. " + output[-240:])
        installed.append(package)

    async def cleanup(self, installed):
        failed = []
        for package in reversed(installed):
            try:
                if (
                    "Success"
                    not in (
                        await self.call("uninstall", package, timeout=25)
                    ).splitlines()
                ):
                    failed.append(package)
            except (OSError, ValueError):
                failed.append(package)
        if failed:
            raise ValueError(
                "Could not remove temporary packages. Check the emulator for "
                + ", ".join(failed)
            )

    async def run(self, root):
        if await select(self.device["name"]) != self.device:
            raise ValueError("The emulator connection changed. Start a new preview.")
        packages = await artifacts(root, self.suffix)
        app, test = (p for p, _ in packages)
        if {app, test} & await self.packages(app):
            raise ValueError(
                "The temporary package name is in use. No apps were replaced."
            )
        installed = []
        start = time.monotonic()
        try:
            for pair in packages:
                pending = asyncio.create_task(self.install(pair, installed))
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    await pending
                    raise
            args = ["shell", "am", "instrument", "-w", "-r"]
            if self.suite:
                args.extend(["-e", "class", self.suite])
            raw = await self.call(
                *args, test + "/" + RUNNER, timeout=180, limit=2_000_000
            )
            result = parse_instrumentation(raw, self.suite)
        finally:
            pending = asyncio.create_task(self.cleanup(installed))
            try:
                await asyncio.shield(pending)
            except asyncio.CancelledError:
                await pending
                raise
        result.update(
            seconds=round(time.monotonic() - start, 1),
            applicationId=app.removesuffix(self.suffix),
            serial=self.device["serial"],
            api=self.device["api"],
        )
        return result
