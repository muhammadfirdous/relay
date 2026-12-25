"""Pinned local models. Discover complete installations in preference order."""

import os
from dataclasses import dataclass
from pathlib import Path

from .workspace import BASE


@dataclass(frozen=True)
class Weights:
    name: str
    filename: str
    url: str
    size: int
    digest: str


MODELS = {
    "7b": Weights(
        "Qwen2.5 Coder 7B",
        "qwen2.5-coder-7b-instruct-q4_k_m.gguf",
        "https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/"
        "13fb94bfda8c8cf22497dc57b78f391a9acb426a/qwen2.5-coder-7b-instruct-q4_k_m.gguf",
        4_683_073_536,
        "509287f78cb4d4cf6b3843734733b914b2c158e43e22a7f4bf5e963800894d3c",
    ),
    "1.5b": Weights(
        "Qwen2.5 Coder 1.5B",
        "qwen.gguf",
        "https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/"
        "f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
        1_117_320_768,
        "cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046",
    ),
}


def models_dir():
    default = Path(os.getenv("RELAY_DATA", BASE / ".relay")) / "models"
    return Path(os.getenv("RELAY_MODELS", default)).expanduser()


def local_weights():
    override = os.getenv("RELAY_GGUF")
    if override is not None:
        if not override:
            return "", ""
        path = Path(override).expanduser()
        for spec in MODELS.values():
            if (
                path.name == spec.filename
                and path.is_file()
                and path.stat().st_size == spec.size
            ):
                return str(path), spec.name
        return str(path), path.stem
    for spec in MODELS.values():
        path = models_dir() / spec.filename
        if path.is_file() and path.stat().st_size == spec.size:
            return str(path), spec.name
    return "", ""
