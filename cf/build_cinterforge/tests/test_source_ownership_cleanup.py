"""Source ownership contract after CFOS producer cleanup."""
from pathlib import Path

def test_if_runtime_owners():
    repo=Path(__file__).resolve().parents[3]
    workspace=repo.parent
    assert (repo/"cf/build_cinterforge/runtime/developer_runtime_bundle.py").is_file()
    assert not (workspace/"CinterForgeOS/build/native/developer_runtime_bundle.py").exists()
    assert (workspace/"CinterForgeWebApp/tools/web_lifecycle/ifplayer/lifecycle.py").is_file()
    assert (workspace/"CinterForgeOS/build/creativeSuite/shared/upstream_catalog.py").is_file() # OS installers belong to OS
