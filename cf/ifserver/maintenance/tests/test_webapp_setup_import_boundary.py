"""Regression: WebApp browser preparation must not initialize IF game engine."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_code_voxel_build_helpers_import_without_loading_if_engine():
    server = Path(__file__).resolve().parents[4]
    script = '''
import sys
from pathlib import Path
from cf.ifserver.maintenance.install.codeoss_install import ensure_codeoss, validate_codeoss_web
from cf.ifserver.maintenance.install.blockbench_install import ensure_blockbench
from cf.ifserver.engine.build_layout import builds_root
assert 'cf.ifserver.engine.core' not in sys.modules, 'WebApp setup imported native IF engine'
assert callable(ensure_codeoss) and callable(ensure_blockbench) and callable(validate_codeoss_web)
assert builds_root(Path.cwd()) == Path.cwd().parent / 'Builds'
'''
    result = subprocess.run([sys.executable, '-c', script], cwd=server,
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
