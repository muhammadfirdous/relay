"""Download one official Qwen GGUF and verify it before enabling it in Relay."""

import argparse
import hashlib
import time

import httpx

from .weights import MODELS, models_dir


def fetch(client, spec, part):
    # Request short ranges so interrupted multi-GB downloads can resume safely.
    chunk_size = 16 * 1024**2
    offset = part.stat().st_size if part.exists() else 0
    if offset > spec.size:
        raise ValueError(f"Unexpected partial file size. Check {part}.")
    retries = 0
    with part.open("ab") as out:
        while offset < spec.size:
            end = min(offset + chunk_size, spec.size) - 1
            headers = {"Range": f"bytes={offset}-{end}"}
            try:
                with client.stream("GET", spec.url, headers=headers) as response:
                    response.raise_for_status()
                    if (
                        response.status_code != 206
                        or response.headers.get("content-range")
                        != f"bytes {offset}-{end}/{spec.size}"
                    ):
                        raise ValueError(
                            "The model server returned an unexpected range."
                        )
                    block = response.read()
                    if len(block) != end + 1 - offset:
                        raise ValueError("Incomplete model data. Rerun to resume.")
            except httpx.TransportError:
                if retries >= 3:
                    raise
                retries += 1
                time.sleep(retries)
                continue
            out.write(block)
            offset += len(block)
            retries = 0
            print(
                f"\r{offset / 1e6:.0f} of {spec.size / 1e6:.0f} MB", end="", flush=True
            )


def verify(path, spec):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != spec.digest:
            raise ValueError(f"Model checksum mismatch at {path}.")


def download(model="7b"):
    spec = MODELS[model]
    target = models_dir() / spec.filename
    target.parent.mkdir(exist_ok=True, parents=True)
    if target.exists():
        verify(target, spec)
        print(f"Verified {spec.name} at {target}")
        return
    part = target.with_suffix(".part")
    print(f"Downloading {spec.name} from Hugging Face...")
    with httpx.Client(follow_redirects=True, timeout=90) as client:
        fetch(client, spec, part)
    try:
        verify(part, spec)
    except ValueError:
        part.unlink(missing_ok=True)
        raise
    part.replace(target)
    print(f"\nVerified and saved {spec.name} to {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=list(MODELS), default="7b")
    download(parser.parse_args().model)
