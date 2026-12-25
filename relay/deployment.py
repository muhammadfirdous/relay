"""Install a normal debug build only after a tested edit has actually been written."""

import asyncio
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

from . import emulator, interaction
from . import project_tests as runner

log = logging.getLogger("uvicorn.error")


def target(workspace, task):
    """Pin the application and emulator to a completed, successful preview."""
    if task.get("testPlan") == "commands":
        config = runner.command_plan(workspace)
        if (
            not config
            or config != task.get("commandPlan")
            or runner.enabled(workspace) != "commands"
            or not (task.get("runs") and task["runs"][-1]["ok"])
        ):
            raise ValueError(
                "The commands or tested project changed. Create a fresh preview."
            )
        return config, None
    config = runner.device(workspace)
    if not config or not config.get("deploy"):
        return None
    proof = task.get("verification") or {}
    device = proof.get("device") or {}
    app = proof.get("applicationId", "")
    if (
        runner.enabled(workspace) != "android"
        or proof.get("plan") != "android"
        or task.get("testDevice") != device
        or any(config.get(k) != device.get(k) for k in ("name", "suite"))
        or not isinstance(app, str)
        or not re.fullmatch(emulator.IDENTIFIER, app)
        or not task.get("runs")
        or not task["runs"][-1].get("ok")
        or not (task["runs"][-1].get("emulator") or {}).get("total")
    ):
        raise ValueError(
            "Create a fresh preview with emulator tests before installing."
        )
    if config.get("postLaunch"):
        interaction.validate(config["postLaunch"])
    return config, app


def applied_files(workspace, task):
    files = runner.snapshot(workspace, task["verification"]["plan"])
    if runner.digest(files) != task["verification"]["tested"] or runner.edge_digest(
        task
    ) != task["verification"].get("edges"):
        raise ValueError(
            "The applied source or tests changed. Preview the current project again."
        )
    return files


def validate_apk(path, expected):
    """Reject split, release, instrumentation and mismatched normal APKs."""
    metadata = path.parent / "output-metadata.json"
    if any(
        not p.is_file() or p.resolve() != p or p.stat().st_nlink != 1
        for p in (path, metadata)
    ):
        raise ValueError("Expected a regular debug APK and Gradle output metadata.")
    if metadata.stat().st_size > 100_000:
        raise ValueError("Invalid APK metadata.")
    info = json.loads(metadata.read_text())
    items = info.get("elements", [])
    if (
        info.get("applicationId") != expected
        or info.get("variantName") != "debug"
        or len(items) != 1
        or items[0].get("outputFile") != path.name
        or items[0].get("type") != "SINGLE"
        or items[0].get("filters")
    ):
        raise ValueError("Expected one debug APK for the tested application ID.")


def launcher(badging, expected):
    package = re.findall(r"(?m)^package: name='([^']+)'", badging)
    activities = re.findall(r"(?m)^launchable-activity: name='([^']+)'", badging)
    if (
        package != [expected]
        or "application-debuggable" not in badging.splitlines()
        or re.search(r"(?m)^instrumentation:", badging)
        or len(activities) != 1
        or not re.fullmatch(emulator.IDENTIFIER, activities[0])
    ):
        raise ValueError(
            "The debug APK must match the tested app and have one launchable activity."
        )
    return expected + "/" + activities[0]


async def build(root, files, app):
    args, env = await runner.prepare(root, "android", files)
    # Keep the original debug identity across installs. Do not copy the keystore
    # into the workspace, cache, task history or test artifacts.
    android = Path(os.environ.get("ANDROID_USER_HOME") or Path.home() / ".android")
    key = android / "debug.keystore"
    if not key.is_file() or key.is_symlink():
        raise ValueError(
            "Build the debug app once in Android Studio to create the local debug keystore."
        )
    script = root / "relay-debug.gradle"
    script.write_text("""allprojects { project ->
    project.plugins.withId("com.android.application") {
        project.androidComponents.finalizeDsl { ext ->
            ext.signingConfigs.debug.storeFile = new File(System.getenv("RELAY_DEBUG_KEYSTORE"))
        }
    }
}
""")
    folder = root / "applied"
    runner.write_tree(folder, files)
    code, output = await runner.command(
        [
            *(a for a in args if a not in runner.TASKS),
            "-I",
            str(script),
            ":app:assembleDebug",
        ],
        folder,
        {**env, "RELAY_DEBUG_KEYSTORE": str(key.resolve())},
        runner.TIMEOUT["android"],
    )
    if code:
        errors = re.findall(r"(?m)^.*(?:error:|^> |^Execution failed).*", output)
        raise ValueError(
            "Debug build failed. "
            + (" ".join(errors[:2])[:320] or "Check the Android Studio build.")
        )
    path = folder / "app/build/outputs/apk/debug/app-debug.apk"
    validate_apk(path, app)
    badging = await emulator.sdk_command(
        [str(emulator.aapt_tool()), "dump", "badging", str(path)], limit=1_000_000
    )
    return path, launcher(badging, app)


async def foreground(session, app):
    # am start can return success even if the app immediately crashes.
    for _ in range(10):
        await asyncio.sleep(0.45)
        state = await session.call(
            "shell", "dumpsys", "activity", "activities", limit=1_000_000
        )
        if re.search(
            r"(?m)^\s*(?:topResumedActivity|mResumedActivity)\s*[:=].*?\s"
            + re.escape(app)
            + r"/",
            state,
        ):
            return
    raise ValueError(
        "The app was installed, but Android did not show it in the foreground. Check the emulator and Logcat."
    )


async def install(session, app, apk, component, progress):
    if await emulator.select(session.device["name"]) != session.device:
        raise ValueError(
            "The selected emulator changed. Check the connection and retry."
        )
    updating = app in await session.packages(app)
    if updating:
        existing = await session.call(
            "shell", "dumpsys", "package", app, limit=1_000_000
        )
        if not re.search(
            r"(?m)^\s*(?:flags|pkgFlags)=\[[^\n\]]*\bDEBUGGABLE\b", existing
        ):
            raise ValueError(
                "An existing installation is not a verified debug app. It was left in place."
            )
    progress(
        "Updating the debug app…" if updating else "Installing the debug app…",
        update=updating,
    )
    # Android enforces matching signatures for -r. Never uninstall on failure.
    try:
        out = await session.call(
            "install", *(["-r"] if updating else []), "-t", str(apk), timeout=90
        )
        if "Success" not in out.splitlines():
            raise ValueError(out[-220:])
    except ValueError as exc:
        if "INCOMPATIBLE" in str(exc) or "SIGNATURE" in str(exc):
            raise ValueError(
                "The installed app has a different signature. Use its original debug signing key. Nothing was uninstalled."
            ) from exc
        raise ValueError(
            "Android could not install the debug build. " + str(exc)[-260:]
        ) from exc
    progress("Launching the app…", installed=True)
    result = await session.call(
        "shell",
        "am",
        "start",
        "-W",
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.LAUNCHER",
        "-n",
        component,
        timeout=35,
    )
    if not re.search(r"(?m)^Status: ok\s*$", result) or re.search(
        r"(?m)^(Error|Exception)", result
    ):
        raise ValueError(
            "The app was installed, but Android could not launch its main activity."
        )
    await foreground(session, app)


async def run(workspace, task, config, starter, *, repairer=None):
    record = task["deployment"]
    started = time.monotonic()
    app = record["applicationId"]

    def progress(message, **data):
        record.update(message=message, **data)
        workspace.save(task)

    def check():
        if target(workspace, task) != (config, app):
            raise ValueError("Emulator settings changed. Check the selected device.")
        return applied_files(workspace, task)

    try:
        progress("Building the applied debug app…")
        files = await asyncio.to_thread(check)
        with tempfile.TemporaryDirectory(prefix="relay-install-") as folder:
            apk, component = await build(Path(folder).resolve(), files, app)
            progress("Checking the selected emulator…", component=component)
            session = await emulator.Session.connect(config, starter, progress)
            progress(
                "Checking the installation…",
                serial=session.device["serial"],
                startup=session.startup,
            )
            await asyncio.to_thread(check)
            await install(session, app, apk, component, progress)
            record["launched"] = True
            record["launchSeconds"] = round(time.monotonic() - started, 1)
            if steps := config.get("postLaunch"):
                try:
                    await interaction.run(session, app, steps, files, progress)
                except ValueError as exc:
                    if not repairer or not record.get("interaction", {}).get(
                        "assertionFailed"
                    ):
                        raise
                    await repairer.recover(
                        str(exc), session, files, apk, component, progress, check
                    )
        record.update(
            status="launched",
            message="Repaired the code and passed the original tests and post-launch check."
            if record.get("repaired")
            else "App opened and all post-launch checks passed."
            if steps
            else "App installed and opened in the foreground.",
        )
    except asyncio.CancelledError:
        record.update(
            status="failed",
            message="Deployment interrupted. Check the emulator before retrying.",
        )
        raise
    except Exception as exc:
        if not isinstance(exc, ValueError):
            log.exception("Deployment failed after Apply")
        record.update(
            status="failed",
            message=str(exc)[:420]
            if isinstance(exc, ValueError)
            else "Deployment failed. Check the local Android SDK and emulator.",
        )
    finally:
        record["seconds"] = round(time.monotonic() - started, 1)
        workspace.save(task)
