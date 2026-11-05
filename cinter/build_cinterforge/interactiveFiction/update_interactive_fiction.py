#!/usr/bin/env python3
"""Entry point for Interactive Fiction update-data maintenance.

The IF backend lives in cinter.ifserver. Keep this script as a thin
entry point so setup and the IF maintenance implementation share one owner.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Direct script execution does not automatically add CinterForgeServer to
# sys.path. Add the package root before importing cinter.ifserver.
SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from cinter.ifserver.maintenance.update_data import main


if __name__ == "__main__":
    raise SystemExit(main())
