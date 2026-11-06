import json
from pathlib import Path
from cinter.ifserver.maintenance.machine_diagnostic import snapshot


def test_find_repo_accepts_hope_root(tmp_path:Path):
    from cinter.ifserver.maintenance.machine_diagnostic import find_repo
    hope=tmp_path/'Cinter'; repo=hope/'CinterForge'
    (repo/'CinterForgeServer/cinter/ifplayer').mkdir(parents=True)
    assert find_repo(hope)==repo.resolve()
