"""CLI entrypoint for launching the loopback-only Afterimage Companion server."""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

from . import hardware
from .app import create_app
from .config import DEFAULT_HOST, DEFAULT_PORT, DEFAULT_PROJECT_NAME, get_data_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch the local-only Afterimage writing companion.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Loopback port to listen on (default: 8765).")
    parser.add_argument("--data-dir", type=Path, default=None, help="Private data directory outside the repository.")
    parser.add_argument("--project", type=str, default=DEFAULT_PROJECT_NAME, help="Initial project name (blank by default).")
    args = parser.parse_args()

    hardware.cap_blas_threads()
    resolved_data = get_data_dir(args.data_dir)
    app = create_app(data_dir=resolved_data, project_name=args.project)
    print(f"Afterimage Companion listening strictly on http://{DEFAULT_HOST}:{args.port}")
    print(f"Private data directory: {resolved_data}")
    print(f"Active project: {args.project}")
    ctx = app.state.ctx
    ctx.settle_in(1.5)
    if ctx.small:
        print("Small-memory Mac detected: companion will wake on demand to save RAM.")
    elif ctx.wake_model():
        print("Waking your local model. It will rest again when Afterimage stops.")
    try:
        uvicorn.run(app, host=DEFAULT_HOST, port=args.port, log_level="warning")
    finally:
        ctx.close()


if __name__ == "__main__":
    main()
