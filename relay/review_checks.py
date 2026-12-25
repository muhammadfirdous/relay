"""Read-only checks. A finding always points into the captured source."""

import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath as Path
from xml.etree import ElementTree as ET


def finding(files, path, line, message, *, related=None, origin="Check"):
    lines = files[path].splitlines()
    line = max(1, min(line, len(lines)))
    return {
        "path": path,
        "line": line,
        "code": lines[line - 1].strip()[:280] if lines else "",
        "message": message,
        "origin": origin,
        "related": related,
    }


def check(name, detail, ok=True):
    return {"name": name, "detail": detail, "ok": ok}


def android_checks(files, trees, checks, issues):
    """Connect simple Android activities to selected layouts in their own source set."""
    layouts = {}
    strings = defaultdict(set)
    for path, tree in trees.items():
        p = Path(path)
        if p.parent.parent.name != "res":
            continue
        root = p.parents[2]
        if p.parent.name == "layout":
            layouts[root, p.stem] = path
        if p.parent.name == "values" and tree.tag == "resources":
            for entry in tree:
                if entry.tag == "string" or entry.get("type") == "string":
                    strings[root].add(entry.get("name"))

    for path, text in files.items():
        p = Path(path)
        if p.suffix not in {".java", ".kt"}:
            continue
        root = next((d.parent for d in p.parents if d.name in ("java", "kotlin")), None)
        names = set(re.findall(r"\bsetContentView\s*\(\s*R\.layout\.(\w+)\s*\)", text))
        if len(names) != 1:
            continue
        layout = layouts.get((root, names.pop()))
        if not layout:
            continue
        tree = trees[layout]
        # A parent layout can inherit IDs from an unselected child.
        if any(node.tag in {"include", "ViewStub", "fragment"} for node in tree.iter()):
            continue
        ids = {
            node.get("{http://schemas.android.com/apk/res/android}id", "").split("/")[
                -1
            ]
            for node in tree.iter()
        }
        lookups = list(
            re.finditer(
                r"(?<![\w.])findViewById(?:<[^>]+>)?\s*\(\s*R\.id\.(\w+)\s*\)", text
            )
        )
        if not lookups:
            continue
        missing = [m for m in lookups if m[1] not in ids]
        for m in missing:
            issues.append(
                finding(
                    files,
                    path,
                    text.count("\n", 0, m.start()) + 1,
                    f"The activity looks up {m[1]}, which is absent from {Path(layout).name}. Check the ID before using the view.",
                    related=layout,
                )
            )
        checks.append(
            check(
                "Android view IDs",
                f"{len(lookups) - len(missing)} of {len(lookups)} view lookups in {p.name} match IDs in {Path(layout).name}.",
                not missing,
            )
        )

    for root, names in strings.items():
        sources = [
            path
            for path in files
            if root in Path(path).parents and path.endswith((".xml", ".kt", ".java"))
        ]
        refs = {
            name
            for path in sources
            for name in re.findall(
                r"(?:@string/|(?<![\w.])R\.string\.)(\w+)", files[path]
            )
        }
        if refs:
            # Resources may also come from dependencies or other source sets.
            unknown = sorted(refs - names)
            detail = f"{len(refs & names)} of {len(refs)} string references resolve in the selected default resources."
            if unknown:
                detail += " Check other resources for " + ", ".join(unknown[:8]) + "."
            checks.append(check("Android strings", detail, not unknown))


def python_calls(files, modules, checks, issues):
    """Compare simple imported function calls without importing any project code."""
    examined = mismatches = 0
    definitions = {}
    for path, tree in modules.items():
        for node in tree.body:
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not node.decorator_list
            ):
                definitions[path, node.name] = node.args

    for path, tree in modules.items():
        imports = {}
        # Be conservative about local names shadowing imported functions.
        nodes = list(ast.walk(tree))
        shadowed = {
            n.id
            for n in nodes
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        }
        shadowed.update(n.arg for n in nodes if isinstance(n, ast.arg))
        shadowed.update(
            n.name
            for n in nodes
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        )
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            module = node.module.replace(".", "/") + ".py"
            if node.level:
                parents = Path(path).parents
                if node.level > len(parents):
                    continue
                module = str(parents[node.level - 1] / module)
            if module not in modules:
                continue
            for alias in node.names:
                local = alias.asname or alias.name
                if local in imports:
                    shadowed.add(local)
                if (module, alias.name) in definitions:
                    imports[local] = (module, alias.name)
        for node in nodes:
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if (
                name in shadowed
                or name not in imports
                or node.keywords
                or any(isinstance(a, ast.Starred) for a in node.args)
            ):
                continue
            target = imports[name]
            args = definitions[target]
            if args.vararg or args.kwonlyargs:
                continue
            examined += 1
            hi = len(args.posonlyargs) + len(args.args)
            lo = hi - len(args.defaults)
            if not lo <= len(node.args) <= hi:
                mismatches += 1
                expected = str(hi) if hi == lo else f"{lo} to {hi}"
                issues.append(
                    finding(
                        files,
                        path,
                        node.lineno,
                        f"The call to {name} supplies {len(node.args)} positional arguments. The function in {target[0]} accepts {expected}.",
                        related=target[0],
                    )
                )
    if examined:
        checks.append(
            check(
                "Python call arguments",
                f"{examined - mismatches} of {examined} direct calls match their imported function signatures.",
                not mismatches,
            )
        )


async def inspect_sources(files, call, checks, issues):
    conflicts, trees, modules = 0, {}, {}
    for path, text in files.items():
        match = re.search(r"^(?:<<<<<<<(?: |$)|>>>>>>>(?: |$))", text, re.MULTILINE)
        if match:
            conflicts += 1
            issues.append(
                finding(
                    files,
                    path,
                    text.count("\n", 0, match.start()) + 1,
                    "Resolve the merge conflict before using this file.",
                )
            )
        if path.endswith(".py"):
            result = await call("check_python", path=path, source=text)
            checks.append(
                check(
                    f"Python syntax · {Path(path).name}", result["detail"], result["ok"]
                )
            )
            if result["ok"]:
                modules[path] = ast.parse(text, path)
            else:
                line = re.search(r"line (\d+)", result["detail"])
                issues.append(
                    finding(files, path, int(line[1]) if line else 1, result["detail"])
                )
        elif path.endswith(".xml"):
            if "<!DOCTYPE" in text or "<!ENTITY" in text:
                checks.append(
                    check(
                        f"XML · {Path(path).name}",
                        "Skipped declarations with a DTD or entity.",
                        False,
                    )
                )
                continue
            try:
                trees[path] = ET.fromstring(text)
            except ET.ParseError as exc:
                checks.append(check(f"XML · {Path(path).name}", str(exc), False))
                issues.append(finding(files, path, exc.position[0], str(exc)))
    checks.insert(
        0,
        check(
            "Merge markers",
            f"Scanned {len(files)} file{'s' if len(files) != 1 else ''}. "
            + (
                f"Found markers in {conflicts}."
                if conflicts
                else "No unresolved conflict markers."
            ),
            not conflicts,
        ),
    )
    if trees:
        checks.append(
            check(
                "XML structure",
                f"Parsed {len(trees)} XML file{'s' if len(trees) != 1 else ''} successfully.",
            )
        )
    android_checks(files, trees, checks, issues)
    if len(modules) > 1:
        python_calls(files, modules, checks, issues)
