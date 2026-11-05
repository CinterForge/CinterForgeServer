#!/usr/bin/env python3
"""Build entry point for Interactive Fiction solution validation."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))

import importlib

SCRIPT_DIR = Path(__file__).resolve().parent.parent
SERVER_DIR = SCRIPT_DIR.parents[1]
REPO_ROOT = SCRIPT_DIR.parents[2]
for candidate in (str(SERVER_DIR), str(REPO_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

main = importlib.import_module("cinter.ifserver.maintenance.solution_validation").main

if __name__ == "__main__":
    raise SystemExit(main())
