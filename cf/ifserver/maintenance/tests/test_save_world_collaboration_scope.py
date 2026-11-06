from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
WORLD=(ROOT/'Runtime/Engine/World/CIFWorldStore.js').read_text()
SYNC=(ROOT/'Server/assets/collaboration_sync.py').read_text()


def test_ifstarter_whole_commit_is_still_worlddata_only():
    block=SYNC[SYNC.index('def _files(root:Path):'):SYNC.index('def _snapshot', SYNC.index('def _files(root:Path):'))]
    assert "if 'WorldData' not in parts: continue" in block

