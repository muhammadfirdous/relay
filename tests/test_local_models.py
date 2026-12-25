"""No network requests or actual multi-GB downloads in these tests."""

import hashlib
import io
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from relay import __main__ as launcher
from relay import download
from relay.model import Model
from relay.weights import MODELS

WEIGHTS = b"GGUF-fake-bytes"


@pytest.fixture
def local(tmp_path, monkeypatch):
    for key in ("RELAY_MODEL", "RELAY_GGUF", "RELAY_BASE_URL", "RELAY_MODELS"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setenv("RELAY_DATA", str(tmp_path))
    for key, spec in MODELS.items():
        monkeypatch.setitem(
            MODELS,
            key,
            replace(
                spec, size=len(WEIGHTS), digest=hashlib.sha256(WEIGHTS).hexdigest()
            ),
        )
    return root


def test_model_order_and_label(local, monkeypatch):
    small = local / MODELS["1.5b"].filename
    large = local / MODELS["7b"].filename
    assert not Model().available
    small.write_bytes(WEIGHTS)
    large.with_suffix(".part").write_bytes(WEIGHTS)
    assert Model().name == "Qwen2.5 Coder 1.5B"
    large.write_bytes(WEIGHTS[:-1])
    assert Model().path == str(small)
    large.write_bytes(WEIGHTS)
    active = Model()
    assert active.available and active.path == str(large)
    assert active.name == "Qwen2.5 Coder 7B"
    monkeypatch.setenv("RELAY_GGUF", str(small))
    assert Model().name == "Qwen2.5 Coder 1.5B"
    monkeypatch.setenv("RELAY_GGUF", "")
    assert not Model().available


def test_external_endpoint_and_custom_gguf_win(local, monkeypatch):
    (local / MODELS["7b"].filename).write_bytes(WEIGHTS)
    custom = local / "another.gguf"
    custom.write_bytes(WEIGHTS)
    monkeypatch.setenv("RELAY_GGUF", str(custom))
    assert Model().name == "another" and Model().path == str(custom)
    monkeypatch.setenv("RELAY_BASE_URL", "http://localhost:1234/v1")
    assert not Model().available
    monkeypatch.setenv("RELAY_MODEL", "explicit")
    assert Model().available and Model().name == "explicit" and not Model().path


def test_launcher_directory(local, monkeypatch):
    (local / MODELS["7b"].filename).write_bytes(WEIGHTS)
    monkeypatch.setenv("RELAY_DATA", str(local / "elsewhere"))
    monkeypatch.setenv("RELAY_MODELS", str(local))
    assert Model().name == "Qwen2.5 Coder 7B"


def test_resume_and_verify(local, monkeypatch):
    spec = MODELS["7b"]
    model = local / spec.filename
    partial = model.with_suffix(".part")
    partial.write_bytes(WEIGHTS[:4])
    requests = []

    def respond(req):
        requests.append(req.headers["range"])
        n = len(WEIGHTS)
        assert str(req.url) == spec.url
        return httpx.Response(
            206, headers={"Content-Range": f"bytes 4-{n - 1}/{n}"}, content=WEIGHTS[4:]
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(download.httpx, "Client", lambda **kwargs: client)
    download.download()
    assert requests == [f"bytes=4-{len(WEIGHTS) - 1}"]
    assert model.read_bytes() == WEIGHTS and not partial.exists()
    download.download()
    model.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        download.download()


@pytest.mark.parametrize("fault", ["corrupt", "ignored", "range"])
def test_invalid_download_never_enabled(local, monkeypatch, fault):
    target = local / MODELS["7b"].filename
    small = local / MODELS["1.5b"].filename
    small.write_bytes(WEIGHTS)
    n = len(WEIGHTS)

    def respond(req):
        return httpx.Response(
            200 if fault == "ignored" else 206,
            headers={"Content-Range": f"bytes {int(fault == 'range')}-{n - 1}/{n}"},
            content=b"x" * n if fault == "corrupt" else WEIGHTS,
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(download.httpx, "Client", lambda **kwargs: client)
    with pytest.raises(ValueError):
        download.download()
    assert not target.exists()
    assert Model().path == str(small) and small.read_bytes() == WEIGHTS


def test_reopen_only_matching_workspace(local, monkeypatch):
    (local / MODELS["7b"].filename).write_bytes(WEIGHTS)
    m = Model()
    w = SimpleNamespace(demo=False, root=local.parent)
    state = {
        "model": m.name,
        "root": str(w.root),
        "demo": False,
        "external": False,
        "recoverySupported": True,
        "edgeTestsSupported": True,
    }
    monkeypatch.setattr(
        launcher, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(state).encode())
    )
    assert launcher.existing_workspace("http://localhost/", w, m)
    for key, value in [
        ("model", "Qwen2.5 Coder 1.5B"),
        ("root", "/other"),
        ("demo", True),
        ("external", True),
        ("edgeTestsSupported", False),
    ]:
        old = state[key]
        state[key] = value
        assert not launcher.existing_workspace("http://localhost/", w, m)
        state[key] = old
