"""Run a bounded, user-configured UI check against the installed debug app."""

import asyncio
import re
import time
from xml.etree import ElementTree

from . import emulator

MAX_STEPS = 16
ID = r"[a-zA-Z_][a-zA-Z0-9_]{0,95}"
ACTIONS = {
    "enter": "Enter text",
    "tap": "Tap",
    "text": "Check text",
    "visible": "Check visibility",
}


def validate(steps):
    """Treat settings as data only. No model, script, coordinate or activity input."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError(f"Choose between 1 and {MAX_STEPS} app steps.")
    for index, step in enumerate(steps, 1):
        if (
            not isinstance(step, dict)
            or set(step) != {"action", "id", "value"}
            or not all(isinstance(v, str) for v in step.values())
            or step["action"] not in ACTIONS
            or not re.fullmatch(ID, step["id"])
        ):
            raise ValueError(
                f"Step {index} needs an action and a valid Android view ID."
            )
        action, value = step["action"], step["value"]
        # adb shell joins arguments on the device. Never forward arbitrary text.
        if action == "enter" and (
            not value.strip() or not re.fullmatch(r"[A-Za-z0-9 .,+:_/-]{1,64}", value)
        ):
            raise ValueError(
                f"Step {index} needs 1–64 simple letters, numbers, spaces or punctuation (.,+:_/-)."
            )
        if action in ("tap", "visible") and value:
            raise ValueError(f"Step {index} does not take a value.")
        if action == "text" and (
            len(value) > 512
            or any(ord(c) < 32 and c != "\n" for c in value)
            or (
                value.startswith("@string/")
                and not re.fullmatch("@string/" + ID, value)
            )
        ):
            raise ValueError(
                f"Step {index} needs a short expected value or @string/name."
            )
    if steps[-1]["action"] not in ("text", "visible"):
        raise ValueError(
            "End with a text or visibility check so Relay can verify the result."
        )


def resolve(steps, files):
    """Resolve simple Android strings from the exact tested source snapshot."""
    validate(steps)
    resolved = []
    for step in steps:
        value = step["value"]
        if step["action"] == "text" and value.startswith("@string/"):
            error = (
                f"Cannot read {value} as a plain string from res/values/strings.xml."
            )
            raw = files.get("app/src/main/res/values/strings.xml", b"")
            if (
                len(raw) > 1_000_000
                or b"<!DOCTYPE" in raw
                or b"<!ENTITY" in raw
                or b"\0" in raw
            ):
                raise ValueError(error)
            try:
                root = ElementTree.fromstring(raw.decode("utf-8"))
            except (UnicodeError, ElementTree.ParseError, ValueError) as exc:
                raise ValueError(error) from exc
            matches = [n for n in root.findall("string") if n.get("name") == value[8:]]
            if (
                len(matches) != 1
                or len(matches[0])
                or not matches[0].text
                or len(matches[0].text) > 512
            ):
                raise ValueError(error)
            value = (
                matches[0]
                .text.replace(r"\n", "\n")
                .replace(r"\'", "'")
                .replace(r"\"", '"')
            )
        resolved.append({**step, "value": value})
    return resolved


def parse_screen(output, app):
    """Discard UI dumps immediately. Only return nodes for the focused app."""
    xml, end, _ = output.partition("</hierarchy>")
    if not end or "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
        raise ValueError("Could not read the Android screen hierarchy.")
    try:
        root = ElementTree.fromstring(xml + end)
    except (ElementTree.ParseError, ValueError) as exc:
        raise ValueError("Android returned an incomplete screen hierarchy.") from exc
    if root.tag != "hierarchy" or len(root) != 1 or root[0].get("package") != app:
        raise ValueError(
            "The selected app is not the active window. Check the emulator."
        )
    return [n.attrib for n in root.iter("node") if n.get("package") == app]


def bounds(node):
    match = re.fullmatch(
        r"\[(\d{1,5}),(\d{1,5})\]\[(\d{1,5}),(\d{1,5})\]", node.get("bounds", "")
    )
    if match:
        x, y, r, b = map(int, match.groups())
        if x < r and y < b:
            return x, y, r, b
    raise ValueError("The control has no visible bounds.")


async def call(session, *args):
    try:
        return await session.call(*args, timeout=10, limit=1_000_000)
    except (ValueError, OSError) as exc:
        # ADB errors can include arbitrary window text. Never persist it.
        raise ValueError(
            "Android did not respond to the app check. Check the selected emulator."
        ) from exc


async def focus(session, app):
    windows = await call(session, "shell", "dumpsys", "window")
    owners = re.findall(
        r"(?m)^\s*mCurrentFocus=Window\{[^\n}]*?\su\d+\s+([^\s/]+)/", windows
    )
    if owners != [app]:
        raise ValueError("The app lost focus. No further input was sent.")


class AssertionMismatch(ValueError):
    """An app assertion failed, while the device itself was responsive."""


def mismatch(target, expected, actual):
    # Only describe numerical differences for fields with matching public labels.
    # Do not send arbitrary text from the emulator to the model or the task log.
    basic = f"The displayed text for {target} did not match the expected value."
    for a, b in zip(expected.splitlines(), actual.splitlines()):
        label, sep, value = a.rpartition(": ")
        name, _, observed = b.rpartition(": ")
        if (
            sep
            and name == label
            and value != observed
            and all(
                re.fullmatch(r"[-+]?\d{1,12}(?:\.\d{1,10})?", n)
                for n in (value, observed)
            )
        ):
            return f"{basic} {label[:48]} expected {value}, got {observed}."
    return basic


async def locate(session, app, target, expected=None):
    for attempt in range(3):
        dump = await call(session, "exec-out", "uiautomator", "dump", "/dev/tty")
        nodes = parse_screen(dump, app)
        await focus(session, app)
        matches = [n for n in nodes if n.get("resource-id") == f"{app}:id/{target}"]
        if len(matches) > 1:
            raise ValueError(
                f"Multiple controls have the ID {target}. Choose a unique view ID."
            )
        error = f"Could not find {target} on screen."
        if matches:
            node = matches[0]
            if node.get("password") != "false":
                raise ValueError("Password fields cannot be used for app checks.")
            x, y, r, b = bounds(node)
            left, top, right, bottom = bounds(nodes[0])
            if not (left <= x < r <= right and top <= y < b <= bottom):
                raise ValueError(f"{target} is outside the active window.")
            if expected is None or node.get("text") == expected:
                return node
            error = mismatch(target, expected, node.get("text", ""))
        if attempt < 2:
            await asyncio.sleep(0.25)
    raise AssertionMismatch(error)


async def perform(session, app, step):
    target, action, value = step["id"], step["action"], step["value"]
    node = await locate(session, app, target, value if action == "text" else None)
    if action in ("text", "visible"):
        return
    if node.get("clickable") != "true" or node.get("enabled") != "true":
        raise ValueError(f"{target} is not an enabled, clickable control.")
    if action == "enter":
        if node.get("class") != "android.widget.EditText":
            raise ValueError(f"{target} is not a text field.")
        if node.get("text") not in ("", node.get("hint")):
            raise ValueError(
                f"{target} is not empty. Relay left the existing text intact."
            )
    x, y, r, b = bounds(node)
    await call(session, "shell", "input", "tap", str((x + r) // 2), str((y + b) // 2))
    if action == "tap":
        return
    field = await locate(session, app, target)
    if (
        field.get("focused") != "true"
        or field.get("class") != "android.widget.EditText"
        or field.get("enabled") != "true"
        or field.get("text") not in ("", field.get("hint"))
    ):
        raise ValueError(f"{target} is not focused and empty. Stopped before typing.")
    await call(session, "shell", "input", "text", value.replace(" ", "%s"))
    keyboard = await call(session, "shell", "dumpsys", "input_method")
    if re.search(r"\bmInputShown=true\b", keyboard):
        await focus(session, app)
        await call(session, "shell", "input", "keyevent", "KEYCODE_BACK")
    await locate(session, app, target, value)


async def run(session, app, steps, files, progress):
    start = time.monotonic()
    report = {"status": "running", "steps": [], "passed": 0, "total": len(steps)}
    progress("Checking the launched app…", interaction=report, launched=True)
    current = None
    try:
        plan = resolve(steps, files)
        if await emulator.select(session.device["name"]) != session.device:
            raise ValueError("The selected emulator connection changed.")
        async with asyncio.timeout(120):
            for number, step in enumerate(plan, 1):
                current = {**step, "status": "running"}
                report["steps"].append(current)
                progress(
                    f"Step {number} of {len(plan)} · {ACTIONS[step['action']]} · {step['id']}"
                )
                await perform(session, app, step)
                if number == len(plan):
                    await focus(session, app)
                current["status"] = "passed"
                report["passed"] = number
        report["status"] = "passed"
    except (TimeoutError, ValueError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError)
            else "The post-launch check timed out."
        )
        if (
            current
            and current["action"] in ("text", "visible")
            and isinstance(exc, AssertionMismatch)
        ):
            report["assertionFailed"] = True
        if current:
            reason = f"Step {report['passed'] + 1} failed. {reason}"
        raise ValueError(reason) from exc
    finally:
        if report["status"] != "passed":
            report["status"] = "failed"
            if current and current["status"] == "running":
                current["status"] = "failed"
        report["seconds"] = round(time.monotonic() - start, 1)
