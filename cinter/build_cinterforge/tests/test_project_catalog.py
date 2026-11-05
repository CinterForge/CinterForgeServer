from pathlib import Path
import json
from cinter.ifplayer.Server.data import project_catalog


def test_catalog_includes_only_supported_editor_source_and_uses_story_names(tmp_path: Path):
    root=tmp_path/'ifplayer'; story=root/'Story'
    for name in ('STORY-Dracula','STORY-Frobozz','STORY-Colossal-Cave-Adventure','STORY-All-Things-Devours','STORY-Zork-I-The-Great-Underground-Empire','STORY-Runtime-Only'):
        for part in ('Source','Data','Story'): (story/name/part).mkdir(parents=True,exist_ok=True)
    (story/'STORY-Dracula/Source/story.ni').write_text('Dracula source')
    (story/'STORY-Colossal-Cave-Adventure/Source/Advent.inf').write_text('CCA source')
    (story/'STORY-All-Things-Devours/Source/devours.inf').write_text('Devours source')
    (story/'STORY-Dracula/Story/dracula.z8').write_bytes(b'Z8')
    (story/'STORY-Colossal-Cave-Adventure/Story/cca.z5').write_bytes(b'Z5')
    (story/'STORY-All-Things-Devours/Story/devours.z5').write_bytes(b'Z5')
    (story/'STORY-Zork-I-The-Great-Underground-Empire/Source/zork1.zil').write_text('ZIL source')
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root)
    ids=[row['id'] for row in payload['projects']]
    assert payload['default']=='STORY-Dracula'
    assert ids == ['STORY-All-Things-Devours','STORY-Colossal-Cave-Adventure','STORY-Dracula']
    titles={row['id']:row['title'] for row in payload['projects']}
    assert titles['STORY-All-Things-Devours']=='All Things Devours'
    assert 'STORY-Zork-I-The-Great-Underground-Empire' not in ids
    assert 'STORY-Runtime-Only' not in ids
    (story/'STORY-Zork-I-The-Great-Underground-Empire/Story/zork1.z3').write_bytes(b'Z3')
    (story/'STORY-Runtime-Only/Story/runtime.z5').write_bytes(b'Z5')
    player=project_catalog.generate_projects_manifest(ifplayer_root=root, mode='player')
    player_ids=[row['id'] for row in player['projects']]
    assert 'STORY-Zork-I-The-Great-Underground-Empire' in player_ids
    assert 'STORY-Runtime-Only' in player_ids
    # Regenerate editor manifest because generate_projects_manifest publishes its result.
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root, mode='editor')
    assert json.loads((story/'projects.json').read_text())==payload
    assert 'window.CINTERFORGE_IF_PROJECTS' in (story/'projects.js').read_text()


def test_catalog_accepts_acquired_generated_inform_source(tmp_path: Path):
    repo=tmp_path/'repo'; root=repo/'CinterForgeServer/cinter/ifplayer'; story=root/'Story'
    project=story/'STORY-The-Library-of-Horror'
    for part in ('Source','Data','Story'): (project/part).mkdir(parents=True,exist_ok=True)
    generated=repo/'Builds/InteractiveFiction/Intermediates/ProductStaging/Interactive Fiction Starter Pack/Sources/STORY-The-Library-of-Horror/Extracted/PunyInform'
    generated.mkdir(parents=True)
    (generated/'library_of_horror.inf').write_text('Inform 6 source')
    (project/'Story/library.z3').write_bytes(b'Z3')
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root)
    assert [row['id'] for row in payload['projects']] == ['STORY-The-Library-of-Horror']



def test_catalog_finds_acquired_source_with_multiple_product_staging_packs(tmp_path: Path):
    repo=tmp_path/'repo'; root=repo/'CinterForgeServer/cinter/ifplayer'; story=root/'Story'
    project=story/'STORY-The-Library-of-Horror'
    for part in ('Source','Data','Story'): (project/part).mkdir(parents=True,exist_ok=True)
    (project/'Story/library.z3').write_bytes(b'Z3')
    staging=repo/'Builds/InteractiveFiction/Intermediates/ProductStaging'
    (staging/'Other Pack/Sources/STORY-Other').mkdir(parents=True)
    generated=staging/'Interactive Fiction Starter Pack/Sources/STORY-The-Library-of-Horror/Extracted/PunyInform'
    generated.mkdir(parents=True)
    (generated/'library_of_horror.inf').write_text('Inform 6 source')
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root)
    assert [row['id'] for row in payload['projects']] == ['STORY-The-Library-of-Horror']


def test_editor_catalog_omits_source_only_project_until_it_has_launch_runtime(tmp_path: Path):
    root=tmp_path/'ifplayer'; project=root/'Story/STORY-Test-Story'
    (project/'Source/test.inform/Source').mkdir(parents=True)
    (project/'Data').mkdir(); (project/'Story').mkdir()
    (project/'Source/test.inform/Source/story.ni').write_text('"Test" by CinterForge')
    assert project_catalog.generate_projects_manifest(ifplayer_root=root)['projects'] == []
    (project/'Story/test.z8').write_bytes(b'Z8')
    assert [row['id'] for row in project_catalog.generate_projects_manifest(ifplayer_root=root)['projects']] == ['STORY-Test-Story']



def test_catalog_exposes_project_thumbnail_without_game(tmp_path: Path):
    root=tmp_path/'ifplayer'; project=root/'Story'/'STORY-Dracula'
    for part in ('Source','Data','Story'): (project/part).mkdir(parents=True,exist_ok=True)
    (project/'Source/story.ni').write_text('source')
    (project/'Story/dracula.z8').write_bytes(b'Z8')
    (project/'thumbnail.png').write_bytes(b'PNG')
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root)
    row=payload['projects'][0]
    assert row['thumbnail']=='STORY-Dracula/thumbnail.png'
    assert row['has_game'] is False



def test_http_catalog_client_refuses_stale_embedded_fallback():
    lobby=(Path(__file__).resolve().parents[3]/'Runtime/Engine/UI/CIFLobby.js').read_text(encoding='utf-8')
    method=lobby.split('static async loadProjectCatalog()',1)[1].split('static catalogLocalProjectBase',1)[0]
    assert 'refusing stale embedded catalog' in method
    assert "if(location.protocol!=='file:')" in method
    assert 'return null;' in method


def test_http_server_has_direct_projects_resource_route():
    server=(Path(__file__).resolve().parents[2]/'engine/ifplayer.py').read_text(encoding='utf-8')
    assert 'if request_path.startswith("/Projects/"):' in server
    assert 'candidate = (story_root / rel).resolve()' in server
    assert 'candidate.is_file()' in server

def test_editor_catalog_finds_authoritative_acquired_source_before_product_staging(tmp_path):
    repo=tmp_path
    root=repo/'CinterForgeServer/cinter/ifplayer'
    project=root/'Story/STORY-The-Library-of-Horror'
    (project/'Story').mkdir(parents=True)
    (project/'Story/library_of_horror.z3').write_bytes(b'Z3')
    acquired=repo/'Builds/InteractiveFiction/Sources/STORY-The-Library-of-Horror/Extracted/PunyInform-v6_8'
    acquired.mkdir(parents=True)
    (acquired/'library_of_horror.inf').write_text('Include "globals.h";\n')
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root,mode='editor')
    assert [row['id'] for row in payload['projects']] == ['STORY-The-Library-of-Horror']
    roots=project_catalog.editor_source_roots(project,root)
    assert (repo/'Builds/InteractiveFiction/Sources/STORY-The-Library-of-Horror').resolve() in roots

def test_runtime_catalog_projection_does_not_write_source_files(tmp_path: Path):
    root=tmp_path/'ifplayer'; project=root/'Story/STORY-Dracula'
    for part in ('Source','Data','Story'): (project/part).mkdir(parents=True,exist_ok=True)
    (project/'Source/story.ni').write_text('source')
    (project/'Story/dracula.z8').write_bytes(b'Z8')
    story=root/'Story'
    sentinel_js='KEEP SOURCE JS\n'; sentinel_json='{"keep":true}\n'
    (story/'projects.js').write_text(sentinel_js); (story/'projects.json').write_text(sentinel_json)
    payload=project_catalog.generate_projects_manifest(ifplayer_root=root,publish=False)
    assert payload['projects'][0]['id']=='STORY-Dracula'
    assert (story/'projects.js').read_text()==sentinel_js
    assert (story/'projects.json').read_text()==sentinel_json


def test_catalog_syncs_agatha_pack_root_thumbnail_into_project(tmp_path: Path):
    repo = tmp_path / 'repo'
    root = repo / 'CinterForgeServer/cinter/ifplayer'
    project = root / 'Story/STORY-Zork-I-The-Great-Underground-Empire'
    for part in ('Source', 'Data', 'Story'):
        (project / part).mkdir(parents=True, exist_ok=True)
    (project / 'Source/zork1.zil').write_text('<ROOM WEST-HOUSE>')
    (project / 'Story/zork1.z3').write_bytes(b'Z3')

    authored = repo / 'Builds/Templates/Input/AssistantTemplates/Interactive Fiction Assistant/Packs/STORY-Zork-I-The-Great-Underground-Empire/thumbnail.png'
    authored.parent.mkdir(parents=True)
    authored.write_bytes(b'AGATHA-ZORK-THUMBNAIL')

    payload = project_catalog.generate_projects_manifest(ifplayer_root=root)

    mirrored = project / 'thumbnail.png'
    assert mirrored.read_bytes() == authored.read_bytes()
    assert payload['projects'][0]['thumbnail'] == 'STORY-Zork-I-The-Great-Underground-Empire/thumbnail.png'
