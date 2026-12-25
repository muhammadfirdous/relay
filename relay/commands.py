"""Per-project commands chosen in Settings. Never take commands from the model."""

import os
import re
import shlex
import shutil
import sys
from pathlib import Path

MANIFESTS = {
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "pyproject.toml",
    "requirements.txt",
    "Cargo.toml",
    "Cargo.lock",
    "Makefile",
    "CMakeLists.txt",
    "go.mod",
    "go.sum",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "Gemfile",
    "Gemfile.lock",
    "Package.swift",
    "composer.json",
    "mix.exs",
    "pubspec.yaml",
    "build.sbt",
    "build.zig",
}


def search_path():
    candidates = [
        str(Path(sys.executable).parent),
        *os.environ.get("PATH", os.defpath).split(os.pathsep),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin",
    ]
    return os.pathsep.join(dict.fromkeys(p for p in candidates if os.path.isabs(p)))


def parse(value):
    try:
        args = shlex.split(value)
    except ValueError as exc:
        raise ValueError("Check the quoting in your test command.") from exc
    if (
        not args
        or len(value) > 500
        or len(args) > 40
        or not re.fullmatch(r"[A-Za-z0-9][\w.+-]*", args[0])
        or any(c in value for c in "\x00\r\n;|&<>\x60$")
        or any(a in ("-c", "-e", "--eval", "-Command") for a in args[1:])
    ):
        raise ValueError(
            "Use an installed program and arguments, with no inline code or shell operators."
        )
    exe = shutil.which(args[0], path=search_path())
    if not exe and args[0] == "node" and sys.platform == "darwin":
        exe = shutil.which("node", path="/Applications/ChatGPT.app/Contents/Resources")
    if not exe:
        raise ValueError(f"Could not find {args[0]} on the local PATH.")
    return [exe, *args[1:]]


def settings(test, verify, auto):
    for cmd in [test, verify]:
        parse(cmd)
    return {"test": test, "verify": verify, "autoRepair": auto}


def context(root, config, phase):
    home = root / "home"
    home.mkdir(parents=True)
    tmp = root / "tmp"
    tmp.mkdir()
    env = {
        "PATH": search_path(),
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "en_US.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "CI": "true",
        "npm_config_offline": "true",
        "CARGO_NET_OFFLINE": "true",
        "GOPROXY": "off",
        "GOCACHE": str(home / "go-build"),
    }
    return parse(config[phase]), env


def production(name, config=None):
    p = Path(name)
    if p.name in MANIFESTS or p.suffix.lower() in {
        ".json",
        ".toml",
        ".yml",
        ".yaml",
        ".md",
        ".txt",
        ".lock",
    }:
        return False
    if any(
        re.search(
            r"(^|[_.-])(tests?|specs?|fixtures?|mocks?|checks?|verify|smoke|e2e|__tests__)([_.-]|$)",
            part,
            re.IGNORECASE,
        )
        for part in p.parts
    ):
        return False
    if re.search(r"(?:Test|Tests|Spec|TestCase|IT)$", p.stem) or p.stem == "conftest":
        return False
    if config:
        for phase in ("test", "verify"):
            if any(Path(arg).name == p.name for arg in shlex.split(config[phase])[1:]):
                return False
    return True
