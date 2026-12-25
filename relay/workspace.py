"""A bounded source tree and a local, per-project document and task store."""

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
EXTENSIONS = {
    ".py",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".java",
    ".rs",
    ".go",
    ".rb",
    ".swift",
    ".c",
    ".h",
    ".cpp",
    ".css",
    ".html",
    ".md",
    ".sql",
    ".kt",
    ".xml",
    ".mjs",
    ".cjs",
    ".mts",
    ".cts",
    ".vue",
    ".svelte",
    ".dart",
    ".scala",
    ".groovy",
    ".php",
    ".cs",
    ".fs",
    ".vb",
    ".cc",
    ".cxx",
    ".hpp",
    ".hh",
    ".hxx",
    ".m",
    ".mm",
    ".r",
    ".lua",
    ".ex",
    ".exs",
    ".clj",
    ".hs",
    ".zig",
    ".pl",
    ".sh",
    ".bash",
    ".zsh",
    ".ps1",
    ".jl",
    ".f90",
    ".ml",
    ".erl",
    ".coffee",
    ".sol",
    ".kts",
    ".pas",
    ".scss",
    ".sass",
    ".less",
    ".graphql",
    ".proto",
    ".asm",
    ".v",
    ".nim",
    ".elm",
    ".hcl",
    ".cu",
}
IGNORE = {
    "dist",
    "build",
    "vendor",
    "node_modules",
    "target",
    "__pycache__",
    "venv",
    "coverage",
    "secrets",
}
MAX_BYTES = 80_000
MAX_UPLOAD = 8 * 1024 * 1024


def allowed(path):
    return (
        not path.is_absolute()
        and path.suffix.lower() in EXTENSIONS
        and not any(
            part.startswith(".") or part.lower() in IGNORE for part in path.parts
        )
        and not re.search(
            r"(credentials?|secrets?|private[_-]?key|\.min\.)", path.name, re.IGNORECASE
        )
        and not re.search(r"[\x00-\x1f\\]", str(path))
    )


class Workspace:
    def __init__(self, repo=None, data=None):
        self.demo = repo is None
        data = Path(data or BASE / ".relay").resolve()
        if repo is not None:
            repo = Path(repo).expanduser().resolve(strict=True)
            if not repo.is_dir() or repo == Path(repo.anchor) or repo == Path.home():
                raise ValueError("Choose a single source repository.")
        identity = (
            "example"
            if self.demo
            else hashlib.sha256(str(repo).encode()).hexdigest()[:20]
        )
        self.home = data / identity
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root = repo or self.home / "dispatch-api"
        if self.demo and not self.root.exists():
            shutil.copytree(
                BASE / "example",
                self.root,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        self.database = self.home / "relay.db"
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(
                    doc UNINDEXED, name, page UNINDEXED, text, tokenize='porter unicode61'
                );
                CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT);
            """)

    def connect(self):
        db = sqlite3.connect(self.database, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    def files(self):
        paths = []
        for directory, dirs, files in os.walk(self.root):
            parent = Path(directory)
            dirs[:] = sorted(
                d
                for d in dirs
                if not d.startswith(".")
                and d.lower() not in IGNORE
                and not (parent / d).is_symlink()
                and (parent / d) != self.home
            )
            for name in sorted(files):
                p = parent / name
                rel = p.relative_to(self.root)
                if (
                    allowed(rel)
                    and not p.is_symlink()
                    and p.is_file()
                    and p.stat().st_nlink == 1
                    and p.stat().st_size <= MAX_BYTES
                ):
                    paths.append(str(rel))
                    if len(paths) >= 500:
                        return paths
        return paths

    def path(self, name):
        rel = Path(name)
        p = self.root / rel
        if (
            not allowed(rel)
            or p.resolve() != p
            or not p.is_file()
            or p.stat().st_size > MAX_BYTES
            or p.stat().st_nlink != 1
        ):
            raise ValueError("Choose a supported source file inside the repository.")
        return p

    def read(self, name):
        text = self.path(name).read_bytes().decode()
        if "\0" in text:
            raise ValueError("Binary file.")
        return text

    def replace(self, before, after):
        """Check all versions before writing, and restore earlier writes on a later error."""
        if before.keys() != after.keys() or not before:
            raise ValueError("Invalid set of files.")
        for name in before:
            if self.read(name) != before[name]:
                raise ValueError(
                    f"{name} has changed. Start a fresh task to avoid overwriting work."
                )
            if len(after[name].encode()) > MAX_BYTES:
                raise ValueError("The edited file exceeds the workspace size limit.")

        # Stage all output on the same volumes as the originals. A staging failure
        # cannot leave the first few files changed while later files are untouched.
        staged = {}
        saved = []
        try:
            for name, body in after.items():
                path = self.path(name)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    staged[name] = Path(f.name)
                    f.write(body.encode())
                shutil.copymode(path, staged[name])
            for name, tmp in staged.items():
                if self.read(name) != before[name]:
                    raise ValueError(
                        f"{name} changed during the operation. Start a fresh task."
                    )
                os.replace(tmp, self.path(name))
                saved.append(name)
        except (OSError, ValueError) as error:
            damaged = []
            for name in reversed(saved):
                try:
                    # Do not overwrite an independent edit that arrived during rollback.
                    if self.read(name) != after[name]:
                        damaged.append(name)
                        continue
                    path = self.path(name)
                    with tempfile.NamedTemporaryFile(
                        dir=path.parent, delete=False
                    ) as f:
                        staged[name] = Path(f.name)
                        f.write(before[name].encode())
                    shutil.copymode(path, staged[name])
                    os.replace(staged[name], path)
                except (OSError, ValueError):
                    damaged.append(name)
            if damaged:
                raise ValueError(
                    "Rollback could not restore " + ", ".join(damaged)
                ) from error
            if isinstance(error, ValueError):
                raise
            raise ValueError(
                "Cannot write all selected files. No changes were kept."
            ) from error
        finally:
            for tmp in staged.values():
                tmp.unlink(missing_ok=True)

    def save(self, task):
        with closing(self.connect()) as db, db:
            db.execute(
                "INSERT INTO tasks VALUES (?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                (task["id"], json.dumps(task)),
            )

    def task(self, id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM tasks WHERE id=?", (id,)).fetchone()
            return json.loads(row[0]) if row else None

    def history(self):
        keys = ("id", "title", "status", "created", "sample", "phase")
        with closing(self.connect()) as db:
            return [
                {k: task.get(k) for k in keys}
                for (raw,) in db.execute("SELECT body FROM tasks ORDER BY rowid DESC")
                for task in [json.loads(raw)]
            ]

    def index(self, name, raw):
        name = Path(name).name[:160]
        if len(raw) > MAX_UPLOAD:
            raise ValueError("Choose a file smaller than 8 MB.")
        if name.lower().endswith(".pdf"):
            from pypdf import PdfReader

            try:
                reader = PdfReader(io.BytesIO(raw))
                if reader.is_encrypted or len(reader.pages) > 150:
                    raise ValueError()
                pages = [p.extract_text() or "" for p in reader.pages]
            except Exception as exc:
                raise ValueError(
                    "Choose a readable, unlocked PDF of up to 150 pages."
                ) from exc
        elif name.lower().endswith((".md", ".txt")):
            pages = [raw.decode("utf-8-sig")]
        else:
            raise ValueError("Supported formats are PDF, Markdown and plain text.")
        doc = uuid.uuid4().hex
        if sum(map(len, pages)) > 1_500_000:
            raise ValueError("Split the document into smaller sections.")
        rows = []
        for index, page in enumerate(pages, 1):
            words = page.split()
            for start in range(0, len(words), 165):
                rows.append((doc, name, index, " ".join(words[start : start + 200])))
                if start + 200 >= len(words):
                    break
        if not rows:
            raise ValueError("No extractable text. Run OCR on scanned pages first.")
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM chunks WHERE name=?", (name,)).fetchone():
                raise ValueError(
                    "That name is already indexed. Remove the previous copy first."
                )
            db.executemany("INSERT INTO chunks VALUES (?,?,?,?)", rows)
        return doc

    def docs(self):
        with closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT doc, name, count(*) AS chunks FROM chunks GROUP BY doc ORDER BY name"
                )
            ]

    def remove(self, doc):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM chunks WHERE doc=?", (doc,))

    def search(self, query):
        stop = {
            "this",
            "that",
            "with",
            "from",
            "into",
            "our",
            "the",
            "and",
            "are",
            "for",
            "use",
            "add",
            "file",
            "function",
            "tests",
            "please",
            "code",
            "should",
            "then",
            "when",
        }
        words = [w for w in re.findall(r"[^\W_]{3,}", query.lower()) if w not in stop][
            :24
        ]
        if not words:
            return []
        match = " OR ".join('"' + w + '"' for w in dict.fromkeys(words))
        with closing(self.connect()) as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT doc, name, page, text FROM chunks WHERE chunks MATCH ? ORDER BY bm25(chunks,0,3,0,1) LIMIT 3",
                    (match,),
                )
            ]
