"""Coordinated edits use one selection, one draft and one approval."""

import json
import re
import textwrap
from difflib import unified_diff
from pathlib import PurePosixPath as Path

from .agents import new_task, schema
from .model import ContextLimit
from .review_checks import check, inspect_sources
from .reviews import MAX_TOTAL, validate_selection
from .workspace import MAX_BYTES

MAX_AI_CHARS = 10000
EDIT_SPEC = schema(
    {
        "edits": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": schema(
                {
                    "action": {
                        "type": "string",
                        "enum": ["insert_before", "insert_after", "replace"],
                    },
                    "line": {"type": "integer"},
                    "through": {"type": "integer"},
                    "code": {"type": "string"},
                }
            ),
        }
    }
)
REVIEW_SPEC = schema(
    {"ok": {"type": "boolean"}, "review": {"type": "string", "maxLength": 180}}
)


def new_edit(paths, request, find=None, replacement=""):
    if find is not None:
        if not find or find == replacement or "\0" in find + replacement:
            raise ValueError("Enter a search string and a different replacement.")
        request = f"Replace {find!r} with {replacement!r} in the selected files."
    elif not request.strip():
        raise ValueError("Describe your change first.")
    task = new_task(request.strip())
    title = "Replace text" if find is not None else "Edit"
    task.update(
        kind="edit",
        paths=paths,
        find=find,
        replacement=replacement,
        progress="",
        title=f"{title} · {len(paths)} file{'s' if len(paths) != 1 else ''}",
    )
    return task


def change_lines(source, result):
    """Resolve all ranges against the same input. Never accept model-provided paths."""
    lines = source.splitlines(keepends=True) or [""]
    changes = result.get("edits") if isinstance(result, dict) else None
    if not isinstance(changes, list) or not 1 <= len(changes) <= 6:
        raise ValueError("The model must return 1–6 edits.")
    newline = "\r\n" if "\r\n" in source else "\n"
    ranges = []
    for edit in changes:
        if not isinstance(edit, dict) or set(edit) != {
            "action",
            "line",
            "through",
            "code",
        }:
            raise ValueError("Invalid edit fields.")
        start, end, action, code = (
            edit[k] for k in ("line", "through", "action", "code")
        )
        if (
            type(start) is not int
            or type(end) is not int
            or not 1 <= start <= end <= len(lines)
        ):
            raise ValueError(f"Line numbers must be between 1 and {len(lines)}.")
        if action not in ("insert_before", "insert_after", "replace") or (
            action != "replace" and end != start
        ):
            raise ValueError("Use a single anchor line to insert code.")
        if (
            not isinstance(code, str)
            or "\0" in code
            or "```" in code
            or re.search(r"^\s*\d+\|", code, re.MULTILINE)
        ):
            raise ValueError(
                "Return only source text in code. Omit line numbers and fences."
            )
        anchor = lines[start - 1]
        code = code.replace("\r\n", "\n").strip("\n")
        if action != "replace" and not code.strip():
            raise ValueError("An insertion cannot be empty.")
        if action != "replace" and not code.startswith((" ", "\t")):
            # Match the indentation of the neighboring line for an unindented insertion.
            indent = anchor[: len(anchor) - len(anchor.lstrip(" \t"))]
            code = textwrap.indent(code, indent)
        lo = start if action == "insert_after" else start - 1
        hi = end if action == "replace" else lo
        content = code.replace("\n", newline)
        if content and (hi < len(lines) or source.endswith("\n")):
            content += newline
        if lo == len(lines) and source and not source.endswith("\n"):
            content = newline + content
        ranges.append((lo, hi, content))
    boundary = len(lines) + 1
    for lo, hi, content in sorted(ranges, reverse=True):
        if hi > boundary or lo == boundary:
            raise ValueError("Use distinct, non-overlapping line ranges.")
        lines[lo:hi] = [content]
        boundary = lo
    result = "".join(lines)
    if result == source or not result.strip():
        raise ValueError("The response made no change or removed all source code.")
    return result


def instruction(request, paths, target):
    """A line starting with an exact file name scopes that instruction to that file."""
    names = {Path(p).name for p in paths}
    scoped = []
    for line in request.splitlines():
        name, sep, _ = line.partition(":")
        if (
            not sep
            or name.strip() not in names | set(paths)
            or name.strip() in {target, Path(target).name}
        ):
            scoped.append(line)
    if not any(s.strip() for s in scoped):
        raise ValueError(
            f"Add an instruction for {Path(target).name} or remove it from the selection."
        )
    return "\n".join(scoped)


def file_diff(name, before, after):
    return "\n".join(
        unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile=name,
            tofile=name,
            n=2,
            lineterm="",
        )
    )


async def draft(model, task, path, source, previous):
    name = Path(path).name
    focus = instruction(task["request"], task["paths"], path)
    numbered = (
        "\n".join(f"{i}|{s}" for i, s in enumerate(source.splitlines(), 1)) or "1|"
    )
    selected = ", ".join(Path(p).name for p in task["paths"])
    references = "\n".join(d["text"][:240] for d in task["sources"])
    context = "\n".join(previous)[-1100:]
    feedback = ""
    for attempt in range(2):
        prompt = f"""Prepare a small edit in one file of a coordinated change.
Selected files: {selected}
{references}
{context}
Current {name} with numbered lines:
{numbered}
End of source.
Requested edit: {focus}
{feedback}
Describe the edit as JSON. For insert_before or insert_after, line and through both equal the given anchor line. For replace use the first and last lines to replace. Use code for new lines only, with correct indentation. No existing lines, markdown or line numbers in code."""
        try:
            raw = await model.ask("developer", prompt, 1200, EDIT_SPEC)
            return change_lines(source, json.loads(raw))
        except ContextLimit as exc:
            raise ValueError(
                f"{name} exceeds model context. Select a smaller file or use Replace text."
            ) from exc
        except (TypeError, ValueError) as exc:
            if attempt:
                raise ValueError(
                    f"Unable to draft {name}. {str(exc)[:200]} No files were written."
                ) from exc
            feedback = f"Correct the last response. {str(exc)[:200]}"


async def review_diff(model, request, diffs):
    """Review the combined diff. Split oversized sets at file boundaries only."""
    body = "\n".join(diffs)
    prompt = f"""Review this proposed change together across the selected files.
Request: {request}
Diff:
{body}
Respond with ok (boolean) and review (one short sentence). Reject only if the change clearly fails the request or introduces a functional error. Never claim you ran tests."""
    try:
        if len(body) > 17000:
            raise ContextLimit("The combined changes are too large.")
        answer = json.loads(await model.ask("reviewer", prompt, 210, REVIEW_SPEC))
        if (
            not isinstance(answer, dict)
            or type(answer.get("ok")) is not bool
            or not isinstance(answer.get("review"), str)
        ):
            raise ValueError("Incomplete reviewer response.")
        return [check("Model review", answer["review"][:330], answer["ok"])]
    except ContextLimit as exc:
        if len(diffs) == 1:
            return [check("Model review", str(exc), False)]
        mid = len(diffs) // 2
        return await review_diff(model, request, diffs[:mid]) + await review_diff(
            model, request, diffs[mid:]
        )
    except (ValueError, TypeError):
        return [
            check(
                "Model review",
                "The model could not complete the review. Try a smaller change.",
                False,
            )
        ]


async def run_edit(task, workspace, tools, model):
    """Build completely in memory. Only the usual Apply route can write a draft."""
    paths = task["paths"]
    literal = task["find"] is not None
    task["engine"] = "Exact text" if literal else model.name

    def step(phase, progress=""):
        task.update(phase=phase, progress=progress)
        workspace.save(task)

    def record(message):
        task["events"].append({"role": task["phase"], "message": message})
        workspace.save(task)

    async def call(name, **kwargs):
        result = await tools.call(name, **kwargs)
        task["calls"].append(
            {
                "role": task["phase"],
                "name": name,
                "detail": kwargs.get("path") or kwargs.get("query"),
            }
        )
        return result

    step("Planner")
    validate_selection(paths, workspace)
    before = {}
    for path in paths:
        text = (await call("read_file", path=path))["text"]
        if not literal and len(text) > MAX_AI_CHARS:
            raise ValueError(
                f"{Path(path).name} exceeds {MAX_AI_CHARS:,} characters. Choose a smaller file or use Replace text."
            )
        before[path] = text
    if sum(len(s.encode()) for s in before.values()) > MAX_TOTAL:
        raise ValueError("The selected files grew beyond 120 KB.")
    if not literal:
        task["sources"] = (await call("search_docs", query=task["request"]))["sources"]
    record(
        f"Read {len(paths)} selected files. Your source files stay unchanged until you approve the patch."
    )

    after, diffs = {}, []
    count = 0
    for i, (path, source) in enumerate(before.items(), 1):
        step("Developer", f"Preparing {Path(path).name} · {i} of {len(paths)}")
        if literal:
            newline = "\r\n" if "\r\n" in source else "\n"
            find = task["find"].replace("\r\n", "\n").replace("\n", newline)
            replacement = (
                task["replacement"].replace("\r\n", "\n").replace("\n", newline)
            )
            count += source.count(find)
            text = source.replace(find, replacement)
            if text == source:
                continue
        else:
            text = await draft(model, task, path, source, diffs)
        if not text.strip() or len(text.encode()) > MAX_BYTES:
            raise ValueError(
                f"The draft for {Path(path).name} is empty or larger than 80 KB."
            )
        after[path] = text
        diffs.append(file_diff(path, source, text))
    if not after:
        raise ValueError(
            "No matching text in the selected files. Check the spelling and case."
        )
    # Keep track of unmatched files too. A later edit could introduce a match.
    task["guards"] = {p: before[p] for p in before if p not in after}
    task["before"] = {p: before[p] for p in after}
    task["after"] = after
    task["skipped"] = [p for p in paths if p not in after]
    label = f"{len(after)} file{'s' if len(after) != 1 else ''}"
    record(
        (
            f"Proposed replacing {count} occurrence{'s' if count != 1 else ''} in {label}."
            if literal
            else f"Prepared a combined patch for {label}."
        )
        + (f" {len(task['skipped'])} files had no match." if task["skipped"] else "")
    )
    step("Reviewer", "Checking all selected files together…")
    checks = []
    issues = []
    await inspect_sources({**before, **after}, call, checks, issues)
    for issue in issues[:12]:
        checks.append(
            check(
                f"{Path(issue['path']).name} · line {issue['line']}",
                issue["message"],
                False,
            )
        )
    if not literal and all(c["ok"] for c in checks):
        checks.extend(await review_diff(model, task["request"], diffs))
    if any(workspace.read(p) != s for p, s in before.items()):
        checks.append(
            check(
                "Source versions",
                "A selected file changed. Create a fresh proposal.",
                False,
            )
        )
    task["checks"] = checks
    if task.get("testPlan"):
        return  # Keep Apply unavailable until project tests finish.
    ok = all(c["ok"] for c in checks)
    record(
        f"Checked {label}. Review the diff before applying the changes."
        if ok
        else "One or more checks failed. Inspect Checks before revising this request."
    )
    task.update(status="ready" if ok else "blocked", phase="Complete", progress="")
    workspace.save(task)
