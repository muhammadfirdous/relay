"""Bounded post-Apply repairs. Prove a candidate in copies before committing it."""

import asyncio
import copy
import logging
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import commands, deployment, edge_cases, emulator, interaction, verification
from . import project_tests as runner
from .edits import file_diff, review_diff

log = logging.getLogger("uvicorn.error")


class Rejected(ValueError):
    """A code candidate failed a check. Infrastructure errors must stop the run."""


async def run_command(config, phase, files):
    with tempfile.TemporaryDirectory(prefix="relay-command-") as tmp:
        root = Path(tmp).resolve()
        ctx = commands.context(root, config, phase)
        return await runner.execute("commands", ctx, root / "project", files)


def diagnostic(report, reason):
    inputs = ", ".join(
        s["id"] + "=" + s["value"] for s in report["steps"] if s["action"] == "enter"
    )
    failed = report["steps"][-1]
    expected = failed["value"] if failed["action"] == "text" else "visible"
    return f"{reason}\nTest inputs: {inputs}.\nExpected {failed['id']}: {expected}"


class Repair:
    def __init__(self, w, task, config, model, tools):
        self.w = w
        self.task = task
        self.config = config
        self.model = model
        self.tools = tools
        self.record = task["deployment"]

    async def validate(self, files, attempt, progress, guard):
        for phase in ("test", "verify"):
            await asyncio.to_thread(guard)
            progress(
                "Running the project tests…"
                if phase == "test"
                else "Repeating the verification command…"
            )
            result = await run_command(self.config, phase, files)
            attempt[phase] = result
            if not result["ok"]:
                if result["exit"] < 0 or result["exit"] in (126, 127):
                    raise ValueError(
                        "Command failed to run. Check the project toolchain."
                    )
                raise Rejected(result["detail"] or f"The {phase} command failed.")

            if phase == "test" and self.task.get("edgeTests"):
                progress("Repeating generated edge cases…")
                edges = await edge_cases.run(self.task["edgeTests"], files)
                attempt["edges"] = edges
                if edges["failed"]:
                    raise Rejected(edges["detail"])

    async def loop(self, files, problem, progress, guard):
        task = self.task
        history = self.record["recovery"] = {
            "cause": problem[:1800],
            "attempts": [],
            "status": "running",
        }
        if "interaction" in self.record:
            history["original"] = copy.deepcopy(self.record["interaction"])
        seen = {runner.digest(files)}
        # Every proposal starts from the approved change, never a rejected repair.
        try:
            if not self.model.available:
                raise ValueError(
                    "Verification failed. Connect a model to repair this edit."
                )
            for n in range(1, verification.MAX_REPAIRS + 1):
                await asyncio.to_thread(guard)
                entry = {"number": n, "status": "running"}
                history["attempts"].append(entry)
                progress(
                    f"Verification failed. Preparing repair {n} of {verification.MAX_REPAIRS}…"
                )
                draft = {
                    **task,
                    "after": task["after"].copy(),
                    "calls": [],
                    "checks": [],
                }
                try:
                    try:
                        path, delta = await verification.repair(
                            draft, self.model, problem, post=True, retry=n > 1
                        )
                    except (ValueError, TypeError) as exc:
                        raise Rejected(
                            "Invalid or unchanged proposal. " + str(exc)[:200]
                        ) from exc
                    entry.update(path=path, diff=delta)
                    repaired = {**files, path: draft["after"][path].encode()}
                    fingerprint = runner.digest(repaired)
                    if fingerprint in seen:
                        raise Rejected("This candidate already failed verification.")
                    seen.add(fingerprint)
                    progress(f"Repair {n} · Reviewing {Path(path).name}…")
                    await verification.static_checks(draft, self.tools)
                    bad = [c["detail"] for c in draft["checks"] if not c["ok"]]
                    if bad:
                        raise Rejected(" ".join(bad)[:500])
                    goal = task["request"].split("\n\n", 1)[0]
                    review = await review_diff(
                        self.model,
                        goal,
                        [
                            file_diff(p, task["before"][p], text)
                            for p, text in draft["after"].items()
                        ],
                    )
                    if any(not r["ok"] for r in review):
                        raise Rejected("Review failed. " + review[0]["detail"])
                    await self.validate(repaired, entry, progress, guard)
                except Rejected as exc:
                    entry.update(status="failed", error=str(exc)[:700])
                    continue
                # No async gap between the final optimistic lock and guarded write.
                guard()
                self.w.replace(
                    {path: task["after"][path]}, {path: draft["after"][path]}
                )
                task["after"] = draft["after"]
                task["verification"]["tested"] = fingerprint
                task["events"].append(
                    {
                        "role": "Developer",
                        "message": f"Fixed {Path(path).name} after verification failed. The original checks passed on the repaired version.",
                    }
                )
                task["postRepairs"] = task.get("postRepairs", []) + [
                    {"path": path, "diff": delta}
                ]
                entry["status"] = "passed"
                history["status"] = "passed"
                self.record["repaired"] = True
                return
            raise ValueError(
                "No repair passed all checks. The approved files were kept. "
                + history["attempts"][-1]["error"][:200]
            )
        finally:
            if history["status"] == "running":
                history["status"] = "failed"
                for entry in history["attempts"]:
                    if entry["status"] == "running":
                        entry["status"] = "failed"


class AndroidRepair(Repair):
    async def recover(self, reason, session, files, apk, component, progress, guard):
        self.session = session
        self.app = self.record["applicationId"]
        self.steps = interaction.resolve(self.config["postLaunch"], files)
        self.changed = False
        problem = diagnostic(self.record["interaction"], reason)
        try:
            await self.loop(files, problem, progress, guard)
        finally:
            if self.changed and not self.record.get("repaired"):
                progress("Restoring the last approved app…")
                try:
                    await deployment.install(
                        session, self.app, apk, component, progress
                    )
                    self.record["restored"] = True
                except (OSError, ValueError) as exc:
                    self.record["restored"] = False
                    raise ValueError(
                        "Could not restore the approved app. Check the emulator before retrying."
                    ) from exc

    async def validate(self, files, attempt, progress, guard):
        if interaction.resolve(self.config["postLaunch"], files) != self.steps:
            raise Rejected("A repair cannot change the expected labels.")
        await asyncio.to_thread(guard)
        progress("Testing the repair with the original Gradle suite…")
        with tempfile.TemporaryDirectory(prefix="relay-retest-") as tmp:
            root = Path(tmp).resolve()
            ctx = await runner.prepare(root, "android", files)
            tests = emulator.Session(self.session.device, self.session.suite)
            ctx = tests.setup(root, ctx)
            folder = root / "candidate"
            result = await runner.execute("android", ctx, folder, files)
            attempt["test"] = result
            if not result["ok"]:
                raise Rejected(result["detail"] or "The Android build failed.")
            progress("Rerunning the instrumentation suite on the selected emulator…")
            device = await tests.run(folder)
            result["emulator"] = device
            if device.get("applicationId") != self.app:
                raise ValueError("The application ID changed during repair.")
            if device["failed"] or device["skipped"]:
                raise Rejected(device["detail"] or "The instrumentation checks failed.")
            coverage = Counter(
                result["cases"] + ["device:" + c for c in device["cases"]]
            )
            if Counter(self.task["verification"]["coverage"]) - coverage:
                raise ValueError("The repair did not preserve the entire test suite.")
            progress("Building the repaired debug app…")
            build_root = root / "normal"
            build_root.mkdir()
            apk, component = await deployment.build(build_root, files, self.app)
            await asyncio.to_thread(guard)

            def installing(message, **data):
                if data.get("installed"):
                    self.changed = True
                progress(message, **data)

            await deployment.install(self.session, self.app, apk, component, installing)
            try:
                await interaction.run(
                    self.session, self.app, self.steps, files, progress
                )
            except ValueError as exc:
                if self.record["interaction"].get("assertionFailed"):
                    raise Rejected(str(exc)) from exc
                raise
            finally:
                attempt["interaction"] = copy.deepcopy(self.record["interaction"])


async def run_commands(w, task, config, model, tools):
    start = time.monotonic()
    record = task["deployment"]

    def progress(message, **data):
        record.update(message=message, **data)
        w.save(task)

    def guard():
        if deployment.target(w, task) != (config, None):
            raise ValueError("The command plan changed.")
        return deployment.applied_files(w, task)

    try:
        progress("Running the verification command on a clean copy…")
        files = await asyncio.to_thread(guard)
        result = await run_command(config, "verify", files)
        record["verificationRun"] = result
        guard()
        if not result["ok"]:
            if result["exit"] < 0 or result["exit"] in (126, 127):
                raise ValueError(
                    "Verification could not run. Check the project toolchain."
                )
            failure = (
                result["detail"] or f"Verification exited with status {result['exit']}."
            )
            if not config.get("autoRepair") or task.get("find") is not None:
                raise ValueError(failure)
            await Repair(w, task, config, model, tools).loop(
                files, failure, progress, guard
            )
        record.update(
            status="verified",
            message="Repaired and passed both project commands."
            if record.get("repaired")
            else "Verification command passed.",
        )
    except asyncio.CancelledError:
        record.update(status="failed", message="Verification interrupted.")
        raise
    except Exception as exc:
        if not isinstance(exc, ValueError):
            log.exception("Project verification failed")
        record.update(
            status="failed",
            message=str(exc)[:460]
            if isinstance(exc, ValueError)
            else "Project verification could not finish.",
        )
    finally:
        record["seconds"] = round(time.monotonic() - start, 1)
        w.save(task)
