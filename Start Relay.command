#!/bin/bash
# Double-click to launch the local workbench. Arguments are forwarded to the CLI.
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
if [ -x .venv/bin/python ]; then
    python_bin="$PWD/.venv/bin/python"
elif [ -x ../../work/venv/bin/python ]; then
    python_bin="$PWD/../../work/venv/bin/python"
    if [ -z "${RELAY_MODELS:-}" ] && [ -z "${RELAY_DATA:-}" ]; then
        export RELAY_MODELS="$PWD/../../work/models"
    fi
else
    echo "Follow the Python setup steps in README.md first."
    exit 1
fi
if [ "$#" -eq 0 ]; then
    set -- --port 8775
fi
exec "$python_bin" -m relay --open "$@"
