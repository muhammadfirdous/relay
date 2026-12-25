import asyncio
import logging
import os
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import deployment, emulator, interaction, project_tests, recovery, startup
from .agents import new_task, run_task
from .client import connect
from .diffs import patch, view
from .edits import MAX_AI_CHARS, new_edit, run_edit
from .model import Model
from .recipes import RECIPES
from .reviews import (
    MAX_FILES,
    MAX_TOTAL,
    markdown,
    new_review,
    run_review,
    validate_selection,
    warnings_for_report,
)
from .verification import Verification
from .workspace import BASE, MAX_UPLOAD, Workspace

STATIC = BASE / "relay/static"
log = logging.getLogger("uvicorn.error")


class TestPlan(BaseModel):
    plan: str = Field(max_length=24)
    emulator: str = Field(default="", max_length=160)
    autoStart: bool = Field(default=False, strict=True)
    deploy: bool = Field(default=False, strict=True)
    autoRepair: bool = Field(default=False, strict=True)
    testCommand: str = Field(default="", max_length=500)
    verifyCommand: str = Field(default="", max_length=500)
    postLaunch: list[dict[str, str]] = Field(
        default_factory=list, max_length=interaction.MAX_STEPS
    )
    suite: str = Field(default="", max_length=300)


class Job(BaseModel):
    request: str = Field(max_length=1600)
    parent: str | None = None
    path: str | None = None


class EditJob(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_FILES)
    request: str = Field(default="", max_length=1600)
    find: str | None = Field(default=None, max_length=800)
    replacement: str = Field(default="", max_length=1600)


class ReviewJob(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=MAX_FILES)
    request: str = Field(default="", max_length=600)


class FindingDecision(BaseModel):
    reason: str | None = Field(default=None, max_length=600)


def create_app(workspace=None, model=None):
    w = workspace or Workspace(os.getenv("RELAY_REPO"), os.getenv("RELAY_DATA"))
    llm = model or Model()
    jobs = {}
    deployments = {}
    queue = asyncio.Lock()
    starter = startup.Starter()

    def get(id):
        task = w.task(id)
        if not task:
            raise HTTPException(404, "Task not found.")
        return task

    async def run(task):
        try:
            async with queue:
                execute = {"edit": run_edit, "review": run_review}.get(
                    task.get("kind"), run_task
                )
                await execute(task, w, app.state.tools, llm)
                if task.get("testPlan"):
                    await Verification(task, w, app.state.tools, llm, starter).finish()
        except asyncio.CancelledError:
            task.update(status="cancelled", phase="Stopped")
            w.save(task)
            raise
        except Exception as exc:
            log.exception("Task failed")
            message = (
                str(exc)[:350]
                if isinstance(exc, ValueError)
                else "The agent could not complete this task. See the server log."
            )
            task.update(status="failed", phase="Failed", error=message)
            w.save(task)
        finally:
            jobs.pop(task["id"], None)

    async def deploy(task, config):
        try:
            async with queue:
                if task.get("testPlan") == "commands":
                    await recovery.run_commands(w, task, config, llm, app.state.tools)
                elif (
                    config.get("autoRepair")
                    and task.get("find") is None
                    and (task.get("testDevice") or {}).get("autoRepair")
                    and task.get("verification", {}).get("coverage")
                ):
                    await deployment.run(
                        w,
                        task,
                        config,
                        starter,
                        repairer=recovery.AndroidRepair(
                            w, task, config, llm, app.state.tools
                        ),
                    )
                else:
                    await deployment.run(w, task, config, starter)
        finally:
            deployments.pop(task["id"], None)

    def schedule(task, config, app_id):
        custom = task["testPlan"] == "commands"
        task["deployment"] = {
            "kind": "commands" if custom else "android",
            "status": "running",
            "message": "Checking the applied project…"
            if custom
            else "Preparing the applied debug build…",
            "name": "Project commands" if custom else config["name"],
            "applicationId": app_id,
            "installed": False,
        }
        w.save(task)
        deployments[task["id"]] = asyncio.create_task(deploy(task, config))
        return {"status": "applied", "deployment": task["deployment"]}

    @asynccontextmanager
    async def lifespan(application):
        async with connect(w) as tools:
            application.state.tools = tools
            for item in w.history():
                if item["status"] == "applied":
                    saved = get(item["id"])
                    if saved.get("deployment", {}).get("status") == "running":
                        report = saved["deployment"].get("interaction")
                        if report and report["status"] == "running":
                            report["status"] = "failed"
                            for step in report["steps"]:
                                if step["status"] == "running":
                                    step["status"] = "failed"
                        saved["deployment"].update(
                            status="failed",
                            message="Relay restarted during deployment. Check the emulator and retry.",
                        )
                        history = saved["deployment"].get("recovery")
                        if history and history["status"] == "running":
                            history["status"] = "failed"
                            for attempt in history["attempts"]:
                                if attempt["status"] == "running":
                                    attempt["status"] = "failed"
                        w.save(saved)
                if item["status"] == "running":
                    w.save(
                        {
                            **get(item["id"]),
                            "status": "cancelled",
                            "phase": "Interrupted",
                        }
                    )
            with closing(w.connect()) as db:
                fresh = (
                    w.demo
                    and not db.execute(
                        "SELECT 1 FROM prefs WHERE key='seed'"
                    ).fetchone()
                )
                if fresh:
                    for file in sorted((BASE / "handbook").glob("*")):
                        if file.is_file() and file.name not in {
                            d["name"] for d in w.docs()
                        }:
                            w.index(file.name, file.read_bytes())
                    for key, recipe in RECIPES.items():
                        await run(new_task(recipe.request, key))
                    with db:
                        db.execute("INSERT INTO prefs VALUES ('seed','1')")
            try:
                yield
            finally:
                pending = [*jobs.values(), *deployments.values()]
                for job in pending:
                    job.cancel()
                await asyncio.gather(*pending, return_exceptions=True)

    app = FastAPI(
        title="Relay",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        origin = request.headers.get("origin")
        expected = "http://" + request.headers.get("host", "")
        if (origin and origin != expected) or request.headers.get(
            "sec-fetch-site"
        ) == "cross-site":
            return JSONResponse(
                {"detail": "Only same-origin requests are allowed."}, 403
            )
        if (
            request.method not in ("GET", "HEAD")
            and request.headers.get("X-Relay") != "workspace"
        ):
            return JSONResponse({"detail": "Use the local Relay interface."}, 403)
        if int(request.headers.get("content-length") or 0) > MAX_UPLOAD + 65536:
            return JSONResponse({"detail": "Upload limit is 8 MB."}, 413)
        res = await call_next(request)
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        )
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Cache-Control"] = "no-store"
        return res

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse({"detail": str(exc)}, 400)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/state")
    async def overview():
        return {
            "repo": w.root.name,
            "editLimits": {
                "files": MAX_FILES,
                "bytes": MAX_TOTAL,
                "chars": MAX_AI_CHARS,
            },
            "reviewLimits": {"files": MAX_FILES, "bytes": MAX_TOTAL},
            "root": str(w.root),
            "demo": w.demo,
            "testing": project_tests.info(w),
            "deploymentSupported": True,
            "postLaunchSupported": True,
            "recoverySupported": True,
            "edgeTestsSupported": True,
            "model": llm.name if llm.available else "",
            "external": bool(llm.endpoint),
            "tools": app.state.tools.catalog,
            "docs": w.docs(),
            "tasks": w.history(),
            "files": (await app.state.tools.call("list_files"))["files"],
        }

    @app.get("/api/testing/emulators")
    async def list_emulators():
        if project_tests.detect(w) != "android":
            raise HTTPException(400, "Open an Android project.")
        warning = ""
        try:
            installed = await startup.installed()
        except (OSError, ValueError):
            installed = []
            warning = "Could not list installed emulators. Check Android Studio Device Manager."
        return {
            "devices": await emulator.devices(),
            "installed": installed,
            "warning": warning,
            "classes": emulator.test_classes(w),
        }

    @app.post("/api/testing")
    async def set_testing(payload: TestPlan):
        if jobs or deployments:
            raise HTTPException(
                409, "Wait for active tasks before changing test settings."
            )
        if payload.plan == "commands":
            if (
                payload.deploy
                or payload.autoStart
                or payload.emulator
                or payload.suite
                or payload.postLaunch
            ):
                raise HTTPException(
                    400, "Choose project commands or an Android emulator plan."
                )
            project_tests.configure(
                w,
                "commands",
                custom={
                    "test": payload.testCommand.strip(),
                    "verify": payload.verifyCommand.strip(),
                    "autoRepair": payload.autoRepair,
                },
            )
            return project_tests.info(w)
        if (
            payload.testCommand
            or payload.verifyCommand
            or (payload.autoRepair and not payload.postLaunch)
        ):
            raise HTTPException(
                400, "Enable post-launch checks or configure project commands first."
            )
        if payload.postLaunch:
            if not payload.deploy or not payload.emulator:
                raise HTTPException(
                    400,
                    "Choose an emulator and enable installation before adding app checks.",
                )
            interaction.validate(payload.postLaunch)
        target = None
        if payload.emulator or payload.suite or payload.autoStart or payload.deploy:
            if payload.plan != "android" or project_tests.detect(w) != "android":
                raise HTTPException(400, "Enable the Android test plan first.")
            if payload.suite and payload.suite not in emulator.test_classes(w):
                raise HTTPException(
                    400, "Choose a discovered instrumentation test class."
                )
            target = {"name": payload.emulator, "suite": payload.suite}
            if payload.deploy:
                target["deploy"] = True
                if payload.postLaunch:
                    target["postLaunch"] = payload.postLaunch
                    if payload.autoRepair:
                        target["autoRepair"] = True
            if payload.autoStart:
                await startup.validate(payload.emulator)
                target["autoStart"] = True
            else:
                await emulator.select(payload.emulator)
            if jobs or deployments:
                raise HTTPException(409, "Wait for active tasks first.")
        project_tests.configure(w, payload.plan, target)
        return project_tests.info(w)

    @app.get("/api/file")
    async def file(path: str):
        return await app.state.tools.call("read_file", path=path)

    @app.get("/api/tasks/{id}")
    def details(id: str):
        task = get(id)
        return {
            **{
                k: v
                for k, v in task.items()
                if k not in {"before", "after", "snapshots", "guards"}
            },
            "files": view(task),
            **(
                {"warnings": warnings_for_report(task)}
                if task.get("kind") == "review"
                else {}
            ),
        }

    @app.post("/api/tasks")
    async def start(payload: Job):
        req = payload.request.strip()
        if not req or not llm.available:
            raise HTTPException(400, "Enter a request and connect a model first.")
        if payload.parent and get(payload.parent).get("kind") == "edit":
            raise HTTPException(
                409, "Use Edit request to revise the complete selection."
            )
        if payload.parent and get(payload.parent)["status"] not in {
            "ready",
            "applied",
            "blocked",
        }:
            raise HTTPException(409, "Start a new task for this version.")
        if payload.path:
            w.path(payload.path)
        return enqueue(new_task(req, parent=payload.parent, path=payload.path))

    def enqueue(task):
        if len(jobs) > 4:
            raise HTTPException(
                429, "The model queue is full. Wait for the current tasks to finish."
            )
        if task.get("kind") != "review" and (plan := project_tests.enabled(w)):
            task["testPlan"] = plan
            if plan == "commands":
                task["commandPlan"] = project_tests.command_plan(w)
            if plan == "android" and (target := project_tests.device(w)):
                task["testDevice"] = target
        w.save(task)
        jobs[task["id"]] = asyncio.create_task(run(task))
        return {"id": task["id"]}

    @app.post("/api/edits")
    async def edit(payload: EditJob):
        if payload.find is None and not llm.available:
            raise HTTPException(400, "Connect a model or use Replace text.")
        validate_selection(payload.paths, w)
        return enqueue(
            new_edit(payload.paths, payload.request, payload.find, payload.replacement)
        )

    @app.post("/api/reviews")
    async def review(payload: ReviewJob):
        if not llm.available:
            raise HTTPException(400, "Connect a model before reviewing source files.")
        validate_selection(payload.paths, w)
        return enqueue(new_review(payload.paths, payload.request, w.root.name))

    @app.get("/api/tasks/{id}/edge-tests")
    def generated_tests(id: str):
        suites = get(id).get("edgeTests")
        if not suites:
            raise HTTPException(404, "No generated tests for this task.")
        return JSONResponse(
            {"version": 1, "suites": suites},
            headers={
                "Content-Disposition": 'attachment; filename="relay-edge-tests.json"'
            },
        )

    @app.get("/api/tasks/{id}/snapshot")
    def snapshot(id: str, path: str):
        source = get(id).get("snapshots", {}).get(path)
        if source is None:
            raise HTTPException(404, "That source was not included in this review.")
        return {"text": source}

    @app.post("/api/reviews/{id}/findings/{index}")
    async def decide(id: str, index: int, payload: FindingDecision):
        task = get(id)
        if task["status"] not in {"reviewed", "partial"}:
            raise HTTPException(409, "Only finished reports can be annotated.")
        if not 0 <= index < len(task["findings"]):
            raise HTTPException(404, "Finding not found.")
        item = task["findings"][index]
        if payload.reason is None:
            item.pop("dismissed", None)
        elif payload.reason.strip():
            item["dismissed"] = payload.reason.strip()
        else:
            raise HTTPException(400, "Enter the reason for dismissing this finding.")
        w.save(task)
        return {"dismissed": item.get("dismissed")}

    @app.get("/api/tasks/{id}/report")
    def report(id: str):
        task = get(id)
        if task["status"] not in {"reviewed", "partial"}:
            raise HTTPException(409, "There is no finished report to download.")
        return PlainTextResponse(
            markdown(task),
            headers={
                "Content-Disposition": f'attachment; filename="relay-review-{id[:8]}.md"'
            },
        )

    @app.post("/api/tasks/{id}/{action}")
    async def action(id: str, action: str):
        task = get(id)
        if action == "stop" and id in jobs:
            jobs[id].cancel()
            await asyncio.gather(jobs[id], return_exceptions=True)
            jobs.pop(id, None)
            if get(id)["status"] == "running":
                w.save({**task, "status": "cancelled"})
            return {"status": get(id)["status"]}
        if deployments and action in {"apply", "undo", "retry-deploy", "verify-app"}:
            raise HTTPException(409, "Wait for the active verification to finish.")
        if task["status"] == "applied" and (
            (
                action == "retry-deploy"
                and task.get("deployment", {}).get("status") == "failed"
            )
            or (
                action == "verify-app"
                and task.get("deployment", {}).get("status") in {"launched", "verified"}
            )
        ):
            try:
                selected = deployment.target(w, task)
                if not selected or jobs:
                    raise ValueError(
                        "Enable installation on the tested emulator and wait for active tasks."
                    )
                if (
                    task.get("testPlan") != "commands"
                    and action == "verify-app"
                    and not selected[0].get("postLaunch")
                ):
                    raise ValueError(
                        "Set up a post-launch check in emulator settings first."
                    )
                deployment.applied_files(w, task)
            except (ValueError, OSError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return schedule(task, *selected)
        if action == "apply" and task["status"] == "ready":
            for path, expected in task.get("guards", {}).items():
                if w.read(path) != expected:
                    raise HTTPException(
                        409, f"{path} changed. Preview a new patch before applying."
                    )
            try:
                project_tests.check_apply(w, task)
                selected = deployment.target(w, task)
                if (
                    selected
                    and selected[0].get("autoRepair")
                    and not (
                        task.get("testDevice") or task.get("commandPlan") or {}
                    ).get("autoRepair")
                ):
                    raise ValueError(
                        "Automatic repair was enabled after this preview. Create a fresh preview."
                    )
                if selected and jobs:
                    raise ValueError(
                        "Wait for active tasks before applying and verifying."
                    )
            except (ValueError, OSError) as exc:
                raise HTTPException(409, str(exc)) from exc
            w.replace(task["before"], task["after"])
            task["status"] = "applied"
            if selected:
                return schedule(task, *selected)
        elif action == "undo" and task["status"] == "applied":
            w.replace(task["after"], task["before"])
            task["status"] = "ready"
            task.pop("deployment", None)
        elif action == "discard" and task["status"] in {"ready", "blocked"}:
            task["status"] = "discarded"
        else:
            raise HTTPException(409, "That action is unavailable for this version.")
        w.save(task)
        return {"status": task["status"]}

    @app.get("/api/tasks/{id}/patch")
    def export(id: str):
        task = get(id)
        if task["status"] not in {"ready", "blocked", "applied"}:
            raise HTTPException(409, "There is no finished diff to download.")
        return PlainTextResponse(
            patch(task),
            headers={
                "Content-Disposition": f'attachment; filename="relay-{id[:8]}.patch"'
            },
        )

    @app.get("/api/docs/search")
    async def search(q: str):
        return await app.state.tools.call("search_docs", query=q[:500])

    @app.post("/api/docs")
    async def upload(file: UploadFile):
        raw = await file.read(MAX_UPLOAD + 1)
        doc = await asyncio.to_thread(w.index, file.filename or "", raw)
        return {"doc": doc}

    @app.delete("/api/docs/{doc}")
    async def remove(doc: str):
        w.remove(doc)
        return {"ok": True}

    app.mount("/static", StaticFiles(directory=STATIC))
    return app
