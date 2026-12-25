import argparse
import json
import os
import threading
import time
import webbrowser
from pathlib import Path
from urllib.request import urlopen

import uvicorn

from .app import create_app
from .model import Model
from .workspace import Workspace


def existing_workspace(url, workspace, model):
    """Only reopen a workbench with the requested repository and model."""
    try:
        with urlopen(url + "api/state", timeout=3) as response:
            state = json.load(response)
    except (OSError, ValueError):
        return False
    return (
        isinstance(state, dict)
        and state.get("recoverySupported")
        and state.get("edgeTestsSupported")
        and state.get("root") == str(workspace.root)
        and state.get("demo") == workspace.demo
        and state.get("external") == bool(model.endpoint)
        and state.get("model") == (model.name if model.available else "")
    )


def main():
    parser = argparse.ArgumentParser(
        description="Run the Relay coding assistant on localhost."
    )
    parser.add_argument(
        "--repo",
        type=Path,
        help="A trusted, local source directory. Defaults to a copy of the example.",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--open", action="store_true", help="Open the browser after startup"
    )
    args = parser.parse_args()
    workspace = Workspace(args.repo or os.getenv("RELAY_REPO"), os.getenv("RELAY_DATA"))
    model = Model()
    url = f"http://127.0.0.1:{args.port}/"
    if args.open and existing_workspace(url, workspace, model):
        webbrowser.open(url)
        return
    app = create_app(workspace, model)

    def launch():
        for _ in range(60):
            if existing_workspace(url, workspace, model):
                webbrowser.open(url)
                return
            time.sleep(0.25)

    if args.open:
        threading.Thread(target=launch, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
