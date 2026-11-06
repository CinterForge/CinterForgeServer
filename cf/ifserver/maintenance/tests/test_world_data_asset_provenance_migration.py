import json
from pathlib import Path

from cinter.ifserver.data import world_data
from cinter.ifserver.assets import asset_management




def test_project_open_does_not_recover_missing_assignment_from_local_assets(tmp_path, monkeypatch):
    world = tmp_path / "WorldData"
    world.mkdir()
    (world / "objects.json").write_text(json.dumps({
        "records": {"7": {"id": "7", "name": "Library Desk", "asset3d": "", "assets": []}}
    }))
    monkeypatch.setattr(world_data, "editable_dir", lambda alias: world)
    from cinter.ifserver.assets import asset_management as am
    monkeypatch.setattr(am, "assets_root", lambda: (_ for _ in ()).throw(AssertionError("local Assets lookup")))

    result = world_data.reconcile_loaded_world_data_provenance("dracula")
    record = json.loads((world / "objects.json").read_text())["records"]["7"]
    assert record["asset3d"] == ""
    assert record["assets"] == []
    assert result["total"] == 0


def test_project_open_does_not_invent_assignments_for_vocabulary(tmp_path, monkeypatch):
    from cinter.ifserver.assets import asset_management as am
    assets=tmp_path/'Assets'; folder=assets/'Objects'/'Door'; folder.mkdir(parents=True)
    (folder/'Door.glb').write_bytes(b'glb')
    (folder/'manifest.json').write_text(json.dumps({'name':'Door','default_version':'Door.glb','versions':[{'file':'Door.glb','provider':'objaverse','asset_id':'door-1','metadata':{'source_uri':'https://example.test/door.glb'}}]}))
    world=tmp_path/'WorldData'; world.mkdir()
    original={'records':{'vocab:door':{'id':'vocab:door','name':'door','asset3d':'','assets':[]}}}
    (world/'vocabulary.json').write_text(json.dumps(original))
    monkeypatch.setattr(am,'assets_root',lambda:assets)
    monkeypatch.setattr(world_data,'editable_dir',lambda alias:world)
    result=world_data.reconcile_loaded_world_data_provenance('dracula')
    saved=json.loads((world/'vocabulary.json').read_text())
    assert saved==original
    assert result['total']==0
    assert result['changed_files']==0


def test_project_open_reports_nested_unknown_provenance_fields(monkeypatch, tmp_path):
    world=tmp_path/'WorldData'; world.mkdir()
    payload={
        'records':{'c1':{'id':'c1','name':'Legacy','assets':[], 'legacy_provenance':{'original_download_url':'<unknown>'}}},
        'asset_provenance':{}
    }
    (world/'characters.json').write_text(json.dumps(payload),encoding='utf-8')
    monkeypatch.setenv('CINTERFORGE_IF_WORLD_DATA_DIR',str(world))
    result=world_data.reconcile_loaded_world_data_provenance('demo')
    assert result['unresolved_fields'] == 1
