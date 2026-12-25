"""Execute only the exact shipped examples. User or model code is never run."""

import re
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

DIGESTS = {
    "events": "685916b0c4eec6cd9dc15d5c2acd45ee44c825ca0d8a2503302ddcee39f16a4c",
    "contacts": "c2f8164060062acb5951760a8896292cc203cc5a84d73dda14e1360fae33e015",
    "webhooks": "1b0b8cfb6eb42b3325902b615e98906d3d5609d678b81f9a00978fc712ef6244",
}


def sample_tests(module, changes):
    names = [f"dispatch/{module}.py", f"tests/test_{module}.py"]
    if (
        list(changes) != names
        or sha256("".join(changes.values()).encode()).hexdigest() != DIGESTS[module]
    ):
        raise ValueError("The sample changed. Use a custom task on the current source.")
    with tempfile.TemporaryDirectory() as directory:
        for name, contents in changes.items():
            target = Path(directory, name)
            target.parent.mkdir()
            target.write_text(contents)
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                "import sys,unittest; sys.path.insert(0, '.'); unittest.main(module=None,argv=['tests','discover','-s','tests','-v'])",
            ],
            cwd=directory,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
    matches = re.findall(
        r"^(test_\w+) .*? \.\.\. (ok|FAIL|ERROR)", result.stderr, flags=re.MULTILINE
    )
    if not matches or result.returncode:
        raise ValueError("Sample tests did not pass. No changes were applied.")
    return [
        {"name": test, "ok": status == "ok", "detail": f"unittest · {names[1]}"}
        for test, status in matches
    ]
