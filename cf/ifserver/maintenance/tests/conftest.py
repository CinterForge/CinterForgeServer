"""Shared pytest bootstrap for the IFPlayer maintenance/regression suite.

The tests exercise both the IFPlayer package directly (``Server`` imports) and
its normal package location inside CinterForgeServer (``cinter.ifserver``
imports).  Establish both import roots when the complete repository is
available instead of making individual tests depend on the directory from
which pytest happened to be launched.
"""
from __future__ import annotations

import sys
from pathlib import Path


TESTS_DIRECTORY = Path(__file__).resolve().parent
IFPLAYER_ROOT = TESTS_DIRECTORY.parents[2]

if str(IFPLAYER_ROOT) not in sys.path:
    sys.path.insert(0, str(IFPLAYER_ROOT))

# Normal repository layout:
# CinterForgeServer/cinter/ifserver/maintenance/tests/conftest.py
CINTER_DIRECTORY = IFPLAYER_ROOT.parent
CINTERFORGE_SERVER_ROOT = CINTER_DIRECTORY.parent
if CINTER_DIRECTORY.name == "cinter" and CINTER_DIRECTORY.is_dir():
    if str(CINTERFORGE_SERVER_ROOT) not in sys.path:
        sys.path.insert(0, str(CINTERFORGE_SERVER_ROOT))
