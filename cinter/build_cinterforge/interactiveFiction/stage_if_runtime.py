#!/usr/bin/env python3
"""Direct CLI entry point for IF Runtime staging.

This file is invoked by path from update-data, so bootstrap CinterForgeServer onto
sys.path before importing the cinter package.
"""

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
from pathlib import Path
import sys

SERVER_ROOT = Path(__file__).resolve().parent.parents[2]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from cinter.ifserver.maintenance.runtime_staging import main, stage, stage_many

if __name__ == "__main__":
    raise SystemExit(main())
