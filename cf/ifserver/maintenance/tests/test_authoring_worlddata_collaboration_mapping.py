from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]

def test_collaboration_maps_ifstarter_wire_paths_to_authoring_worlddata():
    text=(ROOT/'Server/assets/collaboration_sync.py').read_text(encoding='utf-8')
    assert "def _authoring_world_data_root()" in text
    assert "'Authoring'/'WorldData'" in text
    assert "parts[1]=='WorldData'" in text
    assert "target=_ifstarter_local_path(rel) if name=='ifstarter'" in text
    assert "PurePosixPath(story.name)/'WorldData'" in text
    assert "_canonical_story_root" not in text
    assert "_ifstarter_working_path" not in text

