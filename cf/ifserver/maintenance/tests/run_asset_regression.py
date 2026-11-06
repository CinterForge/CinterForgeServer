#!/usr/bin/env python3
"""Run the mandatory complete IFPlayer Assets regression.

This is the acceptance gate for every Assets code change. It intentionally mixes
backend filesystem/provider tests, browser workflow tests, syntax checks, compile
checks, and presentation configuration validation so a targeted green test cannot
be mistaken for an Assets-wide regression pass.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

IFPLAYER = Path(__file__).resolve().parents[3]
SERVER = IFPLAYER.parents[1]
ENV = os.environ.copy()
ENV["PYTHONPATH"] = str(SERVER) + (os.pathsep + ENV["PYTHONPATH"] if ENV.get("PYTHONPATH") else "")


def run(*args: str) -> None:
    print("[asset regression]", " ".join(args), flush=True)
    subprocess.run(args, cwd=SERVER, env=ENV, check=True)


def main() -> int:
    # Run every test in the IFPlayer Assets regression directory. Keeping the
    # gate directory-wide prevents a newly added regression from silently being
    # omitted by a stale hand-maintained file list.
    run(sys.executable, "-m", "pytest", "-q", "cinter/ifserver/maintenance/tests")
    run(sys.executable, "cinter/ifserver/maintenance/tests/asset_ui_full_regression.py")
    for js in sorted((IFPLAYER / "Runtime/Engine/Player").glob("*.js")):
        run("node", "--check", str(js))
    run(
        sys.executable, "-m", "py_compile",
        "cinter/ifplayer/asset_management.py",
        "cinter/ifplayer/asset_library.py",
        "cinter/ifplayer/asset_command.py",
        "cinter/ifplayer/objaverse.py",
        "cinter/ifplayer/ifplayer.py",
        "cinter/ifserver/engine/traversal/presentation.py",
    )
    run(sys.executable, "-m", "json.tool", "cinter/ifplayer/Runtime/Engine/Settings/ifplayer_settings.json")
    print("FULL_ASSET_REGRESSION_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
