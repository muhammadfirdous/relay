"""The planner chooses context, the developer drafts, the reviewer can request one repair."""

import ast
import asyncio
import json
import re
import time
from difflib import unified_diff
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from .checks import sample_tests
from .recipes import RECIPES
from .workspace import BASE


class State(TypedDict, total=False):
    paths: list[str]
    plan: str
    references: str
    attempt: int
    feedback: str
    target: str
    original: str


def new_task(request, sample=None, parent=None, path=None):
    title = RECIPES[sample].title if sample else " ".join(request.split())[:80]
    return {
        "id": uuid4().hex,
        "title": title,
        "request": request,
        "parent": parent,
        "path": path,
        "sample": sample,
        "created": time.time(),
        "status": "running",
        "phase": "Queued",
        "events": [],
        "calls": [],
        "sources": [],
        "checks": [],
        "before": {},
        "after": {},
    }


def schema(fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def extract_code(raw, original):
    marker = chr(96) * 3
    match = re.search(marker + r"[^\n]*\n(.*?)" + marker, raw, re.DOTALL)
    body = (match[1] if match else raw).strip("\r\n").replace("\r\n", "\n")
    if not body.strip() or marker in body or "\0" in body:
        raise ValueError(
            "The model did not return a complete source file. Try a more specific change."
        )
    if original.endswith("\n"):
        body += "\n"
    return body.replace("\n", "\r\n") if "\r\n" in original else body


def preserve_header(original, text, request):
    """Keep an existing module docstring if the model silently drops it."""
    if re.search(
        r"docstring|module doc|documentation|remove comments", request, re.IGNORECASE
    ):
        return text
    try:
        old, new = ast.parse(original), ast.parse(text)
        if ast.get_docstring(old) and not ast.get_docstring(new):
            end = old.body[0].end_lineno
            prefix = "".join(original.splitlines(True)[:end])
            if not prefix.lstrip().startswith("#"):
                newline = "\r\n" if "\r\n" in original else "\n"
                return prefix.rstrip() + newline * 3 + text.lstrip("\r\n")
    except (SyntaxError, ValueError):
        pass  # The reviewer will return a diagnostic to the developer.
    return text


async def run_task(task, workspace, tools, model):
    recipe = RECIPES.get(task["sample"])
    previous = workspace.task(task["parent"]) if task.get("parent") else None
    request = task["request"]
    if previous:
        request = (
            f"Earlier request: {previous['request'][:400]}\nNew request: {request}"
        )
        if previous["status"] in {"ready", "blocked"}:
            for name, original in previous["before"].items():
                if workspace.read(name) != original:
                    raise ValueError("The earlier diff is stale. Create a new task.")
            task.update(
                before=previous["before"].copy(), after=previous["after"].copy()
            )
    task["engine"] = "Guided example" if recipe else model.name

    def begin(role):
        task["phase"] = role
        workspace.save(task)

    def record(role, message):
        task["events"].append({"role": role, "message": message})
        workspace.save(task)

    async def call(name, **args):
        result = await tools.call(name, **args)
        detail = (
            args.get("path") or args.get("query") or f"{len(result['files'])} files"
        )
        task["calls"].append({"role": task["phase"], "name": name, "detail": detail})
        return result

    async def planner(state):
        begin("Planner")
        tree = (await call("list_files"))["files"]
        if not tree:
            raise ValueError("This workspace has no supported source files.")
        query = recipe.query if recipe else task["request"]
        matches = (await call("search_code", query=query))["matches"]
        docs = (await call("search_docs", query=query))["sources"]
        task["sources"] = docs[:1] if recipe else docs
        refs = "\n".join(
            f"{d['name']} p.{d['page']}: {d['text'][:850]}" for d in task["sources"]
        )
        if recipe:
            paths, plan = recipe.paths, recipe.plan
        else:
            ranked = list(
                dict.fromkeys([*task["after"], *(m["path"] for m in matches), *tree])
            )[:24]
            pinned = task.get("path")
            if pinned and pinned not in tree:
                raise ValueError("The selected file is no longer available.")
            possible = [pinned] if pinned else ranked
            spec = schema(
                {
                    "title": {"type": "string"},
                    "path": {"type": "string", "enum": possible},
                    "plan": {"type": "string"},
                }
            )
            prompt = (
                f"Request: {request}\nChoose exactly one file from {possible}.\n"
                f"Search results: {matches[:4]}\nRelevant project notes: {refs[:1000]}\n"
                'Return a JSON object with a 3-6 word task "title", "path" and "plan". The plan is a single short sentence '
                "describing the concrete change to that file."
            )
            answer = json.loads(await model.ask("planner", prompt, 200, spec))
            if answer["path"] not in possible:
                raise ValueError(
                    "The planner did not choose an available file. Select a file in New task."
                )
            paths = [answer["path"]]
            plan = str(answer["plan"])[:400]
            task["path"] = paths[0]
            if title := str(answer.get("title", "")).strip():
                task["title"] = title[:72]
        record("Planner", plan)
        return {
            "paths": paths,
            "plan": plan,
            "references": refs,
            "attempt": 0,
            "feedback": "",
        }

    async def developer(state):
        begin("Developer")
        current = {
            name: (await call("read_file", path=name))["text"]
            for name in state["paths"]
        }
        name = state["paths"][0]
        if recipe:
            if not workspace.demo or any(
                text != (BASE / "example" / f).read_text()
                for f, text in current.items()
            ):
                raise ValueError(
                    "The sample files changed. Create a custom task for this version."
                )
            task["before"] = current
            task["after"] = recipe.edit(current)
            message = recipe.summary
            original = current[name]
        else:
            original = state.get("original", task["after"].get(name, current[name]))
            if len(original) > 4800:
                raise ValueError(
                    "Choose a smaller file. The current model workflow supports 4,800 characters per edit."
                )
            prompt = (
                f"Edit {name}. User request: {request}\nPlan: {state['plan']}\n"
                f"Reference material, only if relevant:\n{state['references'][:1500]}\n"
                f"Current file:\n```\n{original.rstrip(chr(13) + chr(10))}\n```\n"
                f"Reviewer feedback: {state['feedback']}\n"
                "Return the entire edited file in one fenced code block. Preserve all unrelated code, comments, "
                "public functions and imports. Make the smallest possible edit. No prose or usage example."
            )
            text = extract_code(await model.ask("developer", prompt, 2100), original)
            if name.endswith(".py"):
                text = preserve_header(original, text, request)
            if text == original:
                raise ValueError(
                    "The model returned the original file unchanged. Try specifying the desired behavior."
                )
            task["before"].setdefault(name, current[name])
            task["after"][name] = text
            if text == task["before"][name]:
                raise ValueError(
                    "The change would leave this file identical to the version on disk."
                )
            message = (
                f"Prepared a change to {name}."
                if not state["attempt"]
                else f"Revised {name} after review."
            )
        record("Developer", message)
        return {"attempt": state["attempt"] + 1, "target": name, "original": original}

    async def reviewer(state):
        begin("Reviewer")
        checks = []
        for name, body in task["after"].items():
            if name.endswith(".py"):
                check = await call("check_python", path=name, source=body)
                checks.append(dict(name=f"Syntax · {name}", **check))
            else:
                ok = not re.search(r"^(<<<<<<<|=======|>>>>>>>)", body, re.MULTILINE)
                checks.append(
                    {
                        "name": f"Conflict markers · {name}",
                        "ok": ok,
                        "detail": "No conflict markers found."
                        if ok
                        else "Unresolved conflict markers.",
                    }
                )
        feedback = " ".join(c["detail"] for c in checks if not c["ok"])
        if recipe and not feedback:
            tests = await asyncio.to_thread(sample_tests, recipe.module, task["after"])
            checks.extend(tests)
            summary = f"All {len(tests)} tests and both syntax checks passed."
        elif feedback:
            summary = feedback
        else:
            name = state["target"]
            diff = "\n".join(
                unified_diff(
                    state["original"].splitlines(),
                    task["after"][name].splitlines(),
                    lineterm="",
                )
            )
            prompt = (
                f"User request: {request}\nProject notes: {state['references'][:900]}\nFile: {name}\n"
                f"Proposed diff:\n{diff[:6500]}\n"
                'Review only this edit. Respond in JSON with "ok" (boolean) and "review" (one short sentence). '
                "Reject only for a clear functional defect or missing requirement. Do not claim tests ran."
            )
            spec = schema({"ok": {"type": "boolean"}, "review": {"type": "string"}})
            review = json.loads(await model.ask("reviewer", prompt, 220, spec))
            summary = str(review["review"])[:550] or "Review returned no explanation."
            checks.append(
                {"name": "Model review", "detail": summary, "ok": review["ok"] is True}
            )
            if not checks[-1]["ok"]:
                feedback = summary
        task["checks"] = checks
        record("Reviewer", summary)
        return {"feedback": feedback}

    graph = StateGraph(State)
    graph.add_node("plan", planner)
    graph.add_node("develop", developer)
    graph.add_node("review", reviewer)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "develop")
    graph.add_edge("develop", "review")
    graph.add_conditional_edges(
        "review",
        lambda s: (
            "develop" if (s["feedback"] and s["attempt"] < 2 and not recipe) else END
        ),
    )
    result = await graph.compile().ainvoke({"attempt": 0})
    if task.get("testPlan"):
        return  # The test runner owns the final status.
    task.update(status="blocked" if result["feedback"] else "ready", phase="Complete")
    workspace.save(task)
