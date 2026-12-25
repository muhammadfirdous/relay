"""A read-only stdio MCP server, also usable from other MCP clients."""

import os
import re

from mcp.server.fastmcp import FastMCP

from .workspace import Workspace

mcp = FastMCP("Relay workspace", log_level="WARNING")


@mcp.tool()
def list_files() -> dict:
    """List supported source paths in the connected workspace."""
    return {"files": workspace.files()}


@mcp.tool()
def read_file(path: str) -> dict:
    """Read one UTF-8 source file within the project boundary."""
    return {"text": workspace.read(path)}


@mcp.tool()
def search_code(query: str) -> dict:
    """Rank filenames and code snippets by matching terms."""
    words = set(re.findall(r"[a-z0-9]{3,}", query.lower())) - {
        "the",
        "add",
        "and",
        "for",
        "with",
        "this",
        "that",
        "from",
        "our",
        "use",
    }
    hits = []
    for name in workspace.files():
        try:
            lines = workspace.read(name).splitlines()
        except (OSError, ValueError):
            continue
        filename = name.lower()
        bonus = 3 * sum(w in filename for w in words)
        if filename in query.lower():
            bonus += 100
        best, number, example = max(
            (
                (sum(w in line.lower() for w in words), n, line[:150])
                for n, line in enumerate(lines, 1)
            ),
            default=(0, 0, ""),
        )
        if best + bonus:
            hits.append(
                {
                    "path": name,
                    "line": number,
                    "snippet": example,
                    "score": best + bonus,
                }
            )
    return {"matches": sorted(hits, key=lambda r: -r["score"])[:10]}


@mcp.tool()
def search_docs(query: str) -> dict:
    """Retrieve up to three ranked passages with document and page citations."""
    return {"sources": workspace.search(query)}


@mcp.tool()
def check_python(path: str, source: str) -> dict:
    """Compile proposed Python in memory for syntax errors without running it."""
    if len(source) > 80000:
        return {"ok": False, "detail": "File too large for a syntax check."}
    try:
        compile(source, path, "exec", dont_inherit=True)
        return {"ok": True, "detail": "Python syntax passed."}
    except (SyntaxError, ValueError) as exc:
        return {"ok": False, "detail": str(exc)}


if __name__ == "__main__":
    workspace = Workspace(os.getenv("RELAY_REPO"), os.getenv("RELAY_DATA"))
    mcp.run(transport="stdio")
