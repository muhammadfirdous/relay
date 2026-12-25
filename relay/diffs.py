"""Render the exact stored change for the UI and for git apply."""

from difflib import SequenceMatcher, unified_diff
from html import escape

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_for_filename
from pygments.util import ClassNotFound


def colors(name, contents):
    try:
        lexer = get_lexer_for_filename(name, stripnl=False, ensurenl=False)
        return highlight(contents, lexer, HtmlFormatter(nowrap=True)).splitlines()
    except ClassNotFound:
        return escape(contents).splitlines()


def view(task):
    result = []
    for name, after in task["after"].items():
        before = task["before"][name]
        old, new = before.splitlines(), after.splitlines()
        src, dst = colors(name, before), colors(name, after)
        rows = []
        added = removed = 0
        for op, i, j, k, l in SequenceMatcher(
            None, old, new, autojunk=False
        ).get_opcodes():
            if op in {"delete", "replace"}:
                removed += j - i
                rows.extend(
                    [x + 1, None, "-", src[x] if x < len(src) else escape(old[x])]
                    for x in range(i, j)
                )
            if op in {"insert", "replace"}:
                added += l - k
                rows.extend(
                    [None, x + 1, "+", dst[x] if x < len(dst) else escape(new[x])]
                    for x in range(k, l)
                )
            if op == "equal":
                rows.extend(
                    [
                        x + 1,
                        k + x - i + 1,
                        " ",
                        src[x] if x < len(src) else escape(old[x]),
                    ]
                    for x in range(i, j)
                )
        result.append({"name": name, "rows": rows, "added": added, "removed": removed})
    return result


def patch(task):
    body = []
    for path, text in task["after"].items():
        original = task["before"][path]
        body.append(f"diff --git a/{path} b/{path}\n")
        for line in unified_diff(
            original.splitlines(True), text.splitlines(True), "a/" + path, "b/" + path
        ):
            body.append(
                line
                if line.endswith("\n")
                else line + "\n\\ No newline at end of file\n"
            )
    return "".join(body)
