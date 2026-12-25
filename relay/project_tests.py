"""Fixed local test plans for explicitly trusted workspaces.

A disposable build directory protects the working tree from ordinary build
outputs. It is not a security boundary. Only enable this for trusted code.
"""

import asyncio
import hashlib
import json
import os
import re
import signal
import sys
import time
from contextlib import closing
from pathlib import Path
from xml.etree import ElementTree

from . import commands
from .workspace import IGNORE, allowed

PLANS = {
    "commands": "Project commands",
    "android": "Android Gradle",
    "python": "Python unittest",
}
TIMEOUT = {"commands": 120, "android": 180, "python": 30}
TASKS = (
    ":app:testDebugUnitTest",
    ":app:assembleDebug",
    ":app:assembleDebugAndroidTest",
)
MAX_PROJECT = 40_000_000
MAX_OUTPUT = 64000


def detect(w):
    root = w.root
    if w.demo:
        return ""
    if (root / "gradle/wrapper/gradle-wrapper.properties").is_file() and any(
        (root / "app" / build).is_file()
        for build in ("build.gradle", "build.gradle.kts")
    ):
        return "android"
    if (root / "tests").is_dir() or any(root.glob("test*.py")):
        return "python"
    return ""


def enabled(w):
    with closing(w.connect()) as db:
        row = db.execute("SELECT value FROM prefs WHERE key='test_plan'").fetchone()
    return row[0] if row else ""


def device(w):
    with closing(w.connect()) as db:
        row = db.execute("SELECT value FROM prefs WHERE key='test_device'").fetchone()
    return json.loads(row[0]) if row else None


def command_plan(w):
    with closing(w.connect()) as db:
        row = db.execute("SELECT value FROM prefs WHERE key='command_plan'").fetchone()
    return json.loads(row[0]) if row else None


def configure(w, plan, target=None, custom=None):
    if plan == "commands":
        if w.demo or not custom:
            raise ValueError(
                "Choose a trusted repository and specify both project commands."
            )
        custom = commands.settings(
            custom["test"], custom["verify"], custom["autoRepair"]
        )
    elif plan and (plan not in PLANS or plan != detect(w)):
        raise ValueError("This project does not support that test plan.")
    if target and plan != "android":
        raise ValueError("Emulator tests require the Android plan.")
    with closing(w.connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO prefs VALUES ('test_plan',?)", (plan,))
        db.execute(
            "INSERT OR REPLACE INTO prefs VALUES ('command_plan',?)",
            (json.dumps(custom),),
        )
        db.execute(
            "INSERT OR REPLACE INTO prefs VALUES ('test_device',?)",
            (json.dumps(target),),
        )


def info(w):
    plan, available = enabled(w), detect(w)
    return {
        "plan": plan,
        "available": available,
        "commands": command_plan(w),
        "device": device(w),
        "label": PLANS.get(plan or available, ""),
    }


def included(rel, plan):
    name = rel.as_posix()
    if plan == "commands":
        return (
            allowed(rel)
            or rel.name in commands.MANIFESTS
            or (
                rel.suffix in {".csproj", ".sln", ".fsproj", ".vcxproj"}
                and not rel.name.startswith(".")
            )
        )
    if plan == "python":
        return rel.suffix == ".py" and allowed(rel)
    if name.startswith("app/src/"):
        return not re.search(
            r"(?i)(secret|credentials|google-services\.json|private[_-]?key|\.(?:jks|keystore|pem|p12)$)",
            rel.name,
        )
    return name in {
        "gradle.properties",
        "gradle/libs.versions.toml",
        "gradle/gradle-daemon-jvm.properties",
        "gradle/wrapper/gradle-wrapper.properties",
        "app/proguard-rules.pro",
        *(
            n + ext
            for n in ("build", "app/build", "settings")
            for ext in (".gradle", ".gradle.kts")
        ),
    }


def snapshot(w, plan):
    if (
        not plan
        or (plan != "commands" and detect(w) != plan)
        or (plan == "commands" and enabled(w) != "commands")
    ):
        raise ValueError("The project test configuration changed. Check Settings.")
    files = {}
    total = 0

    def failed(e):
        raise ValueError("Could not read the project test inputs.") from e

    for directory, dirs, names in os.walk(w.root, onerror=failed):
        base = Path(directory)
        dirs[:] = [
            d
            for d in dirs
            if d.lower() not in IGNORE and not d.startswith(".") and base / d != w.home
        ]
        if any((base / d).is_symlink() for d in dirs):
            raise ValueError("Linked directories cannot be used for project tests.")
        for name in names:
            path = base / name
            rel = path.relative_to(w.root)
            if name.startswith(".") or not included(rel, plan):
                continue
            if (
                path.is_symlink()
                or not path.is_file()
                or path.resolve() != path
                or path.stat().st_nlink != 1
            ):
                raise ValueError("Project tests require regular files without links.")
            if path.stat().st_size + total > MAX_PROJECT or len(files) >= 3000:
                raise ValueError("Project tests support up to 3,000 inputs and 40 MB.")
            data = path.read_bytes()
            total += len(data)
            files[str(rel)] = data
    return files


def digest(files):
    state = hashlib.sha256()
    for path, data in sorted(files.items()):
        state.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
    return state.hexdigest()


def candidate(files, task):
    changes = task["after"]
    if not changes or changes.keys() != task["before"].keys():
        raise ValueError("Missing draft files.")
    for path, source in {**task.get("guards", {}), **task["before"]}.items():
        if files.get(path) != source.encode():
            raise ValueError(
                f"{path} changed or is outside the test plan. Start a fresh edit."
            )
    return {**files, **{p: s.encode() for p, s in changes.items()}}


def edge_digest(task):
    suites = task.get("edgeTests")
    if suites:
        return hashlib.sha256(json.dumps(suites, sort_keys=True).encode()).hexdigest()


def check_apply(w, task):
    plan = enabled(w)
    proof = task.get("verification", {})
    if not plan and not task.get("testPlan"):
        return
    if (
        not proof
        or (plan and plan != proof["plan"])
        or task.get("testPlan") != proof["plan"]
    ):
        raise ValueError("This proposal needs project tests. Create a fresh preview.")
    if proof["plan"] == "commands" and (
        not command_plan(w) or task.get("commandPlan") != command_plan(w)
    ):
        raise ValueError("The project commands changed. Create a fresh preview.")
    current_device = device(w)
    # The way an emulator was started does not alter coverage of an existing proof.
    tested_device = proof.get("device")
    if tested_device != task.get("testDevice") or (
        current_device
        and any(
            (tested_device or {}).get(k) != current_device.get(k)
            for k in ("name", "suite")
        )
    ):
        raise ValueError("Emulator test settings changed. Create a fresh preview.")
    files = snapshot(w, proof["plan"])
    if (
        proof.get("edges") != edge_digest(task)
        or digest(files) != proof["source"]
        or digest(candidate(files, task)) != proof["tested"]
    ):
        raise ValueError("The tested code or tests changed. Create a fresh preview.")


def write_tree(root, files):
    root.mkdir()
    for path, body in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)


async def command(argv, cwd, env, timeout, *, output_limit=MAX_OUTPUT):
    """No shell, bounded output and a separate process group for cancellation."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    output = bytearray()
    try:
        async with asyncio.timeout(timeout):
            while chunk := await proc.stdout.read(16384):
                output.extend(chunk)
                del output[:-output_limit]
            await proc.wait()
    except (TimeoutError, asyncio.CancelledError) as error:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.communicate()
        if isinstance(error, asyncio.CancelledError):
            raise
        message = f"Stopped after {timeout} seconds."
        raise ValueError(message) from error
    return proc.returncode, output.decode(errors="replace")


UNITTEST = r"""
import io, json, os, sys, unittest
sys.path.insert(0, os.getcwd())
suite=unittest.defaultTestLoader.discover("tests" if os.path.isdir("tests") else ".")
class Report(unittest.TextTestResult):
    def startTest(self,test):
        ids.append(test.id())
        super().startTest(test)
ids=[]
result=unittest.TextTestRunner(stream=io.StringIO(),resultclass=Report).run(suite)
failures=[(str(t),msg[-1100:]) for t,msg in (result.failures+result.errors)[:3]]
print("\nRELAY_RESULT="+json.dumps([ids,failures,len(result.skipped)]))
sys.exit(0 if result.wasSuccessful() else 1)
"""


def android_report(root):
    names, failures, skipped = [], [], 0
    results = root / "app/build/test-results/testDebugUnitTest"
    for xml in sorted(results.glob("TEST-*.xml")):
        if xml.is_symlink() or xml.resolve() != xml or xml.stat().st_size > 4_000_000:
            raise ValueError("Invalid Gradle test report.")
        for case in ElementTree.parse(xml).iter("testcase"):
            name = case.get("classname", "") + "." + case.get("name", "")
            names.append(name)
            skipped += int(case.find("skipped") is not None)
            for child in case:
                if child.tag in ("error", "failure"):
                    failures.append(
                        (name, child.get("message") or (child.text or "")[:500])
                    )
    return names, failures, skipped


def gradle(files):
    props = files["gradle/wrapper/gradle-wrapper.properties"].decode()
    match = re.search(r"/gradle-([0-9.]+)-(bin|all)\.zip", props)
    if not match:
        raise ValueError("Relay requires a cached Gradle release.")
    version, flavor = match.groups()
    cache = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle")).resolve()
    origin = cache / "wrapper/dists" / f"gradle-{version}-{flavor}"
    dist = next(origin.glob(f"*/gradle-{version}/bin/gradle"), None)
    if not dist or not (cache / "caches").is_dir():
        raise ValueError(
            "Build the trusted project once in Android Studio to cache Gradle and dependencies."
        )
    return str(dist), cache


def sdk_root():
    return Path(
        os.getenv("ANDROID_HOME")
        or os.getenv("ANDROID_SDK_ROOT")
        or Path.home() / "Library/Android/sdk"
    )


async def prepare(directory, plan, files):
    home = directory / "home"
    tmp = directory / "tmp"
    home.mkdir()
    tmp.mkdir()
    env = {
        "PATH": os.defpath,
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "en_US.UTF-8",
    }
    if plan == "python":
        return [sys.executable, "-I", "-B", "-S", "-c", UNITTEST], env
    binary, cache = gradle(files)
    sdk = sdk_root()
    java = Path(
        os.getenv("JAVA_HOME")
        or "/Applications/Android Studio.app/Contents/jbr/Contents/Home"
    )
    if not (java / "bin/java").is_file() or not (sdk / "platforms").is_dir():
        raise ValueError(
            "Set JAVA_HOME and ANDROID_HOME to a working JDK and Android SDK."
        )
    store = directory / "gradle"
    store.mkdir()
    # Use a private copy of cached dependencies, never global init scripts or credentials.
    copy = [
        "/bin/cp",
        "-cR" if sys.platform == "darwin" else "-R",
        str(cache / "caches"),
        str(store),
    ]
    code, _ = await command(copy, directory, env, 90)
    if code:
        raise ValueError(
            "Could not prepare the local Gradle cache. Check disk space and permissions."
        )
    env.update(
        JAVA_HOME=str(java),
        ANDROID_HOME=str(sdk),
        GRADLE_USER_HOME=str(store),
        ANDROID_USER_HOME=str(home / ".android"),
        PATH=str(java / "bin") + os.pathsep + os.defpath,
        JAVA_TOOL_OPTIONS=f'-Duser.home="{home}" -Djava.io.tmpdir="{tmp}"',
    )
    return [
        binary,
        "--offline",
        "--no-daemon",
        "--no-configuration-cache",
        "--max-workers=3",
        "--console=plain",
        *TASKS,
    ], env


async def execute(plan, context, directory, files):
    argv, env = context
    started = time.monotonic()
    write_tree(directory, files)
    code, out = await command(argv, directory, env, TIMEOUT[plan])
    if plan == "commands":
        names, failures, skipped = ["project command"], [], 0
    elif plan == "android":
        names, failures, skipped = android_report(directory)
    elif "RELAY_RESULT=" in out:
        names, failures, skipped = json.loads(
            out.rsplit("RELAY_RESULT=", 1)[1].splitlines()[0]
        )
    else:
        names, failures, skipped = [], [], 0
    passed = code == 0 and bool(names) and not failures and not skipped
    detail = ""
    if failures:
        detail = "\n".join(f"{name}\n{message}" for name, message in failures[:3])
    elif code:
        lines = out.splitlines()
        start = next(
            (
                i
                for i, s in enumerate(lines)
                if re.search(r": error:|^e: |^FAILURE:|Traceback", s)
            ),
            max(0, len(lines) - 10),
        )
        detail = "\n".join(lines[start : start + 16])
    elif skipped:
        detail = f"{skipped} skipped tests. A complete run is required."
    elif not names:
        detail = "No tests discovered. Check the configured test suite."
    detail = (
        detail.replace(str(directory), ".")
        .replace(str(directory.parent), "<temporary>")
        .replace(str(Path.home()), "~")
    )
    return {
        "ok": passed,
        "total": len(names),
        "failed": int(bool(code)) if plan == "commands" else len(failures),
        "skipped": skipped,
        "seconds": round(time.monotonic() - started, 1),
        "detail": detail[:1800],
        "cases": sorted(names),
        "exit": code,
    }
