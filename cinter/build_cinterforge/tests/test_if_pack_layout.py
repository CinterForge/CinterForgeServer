from __future__ import annotations
import json, shutil, subprocess, sys
from pathlib import Path
from cinter.build_cinterforge.interactiveFiction import build_if_packs, stage_if_story_products
from cinter.build_cinterforge.interactiveFiction.if_build_layout import product_staging_root, packs_root

SID='STORY-Dracula'
ROW={'story_id':SID,'alias':'dracula','title':'Dracula','primary_agent':'Agatha'}

def _repo(tmp_path:Path)->Path:
    repo=tmp_path
    real=Path(stage_if_story_products.__file__).resolve().parents[1]/'ifplayer'
    dst=repo/'CinterForgeServer/cinter/ifplayer'
    shutil.copytree(real,dst)
    staging=product_staging_root(repo)
    graph=staging/'Graphs'/SID; graph.mkdir(parents=True)
    (graph/'canonical_graph.json').write_text('{}\n')
    (graph/'dungeon_map.json').write_text('{}\n')
    (graph/'dungeon_map.gltf').write_text('{}\n')
    svg=graph/'SVG'; svg.mkdir(); (svg/'ifplayer_panels.json').write_text('{}\n'); (svg/'ifplayer.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><g class="edge"><path d="M0 0L1 1"/></g></svg>\n')
    (graph/'marker.txt').write_text('dracula-generated\n')
    story=staging/'Stories'/SID; story.mkdir(parents=True)
    (story/'dracula.z8').write_bytes(b'Z8')
    unified=staging/'UnifiedScene'; unified.mkdir(parents=True); (unified/'unified_scene.json').write_text('{}\n')
    default=repo/'Builds/InteractiveFiction/Assets/Animated/Default'; default.mkdir(parents=True); (default/'DefaultCharacter.glb').write_bytes(b'glb')
    return repo

def _stage_one(repo:Path,monkeypatch):
    monkeypatch.setattr(stage_if_story_products,'_registry',lambda _:[ROW])
    monkeypatch.setattr(build_if_packs,'_registry',lambda _:[ROW])
    monkeypatch.setenv('CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL','https://usdzs.ucreg.io/assets')
    return stage_if_story_products.stage(repo)

def test_source_root_and_python_boundary():
    root=Path(stage_if_story_products.__file__).resolve().parents[1]/'ifplayer'
    assert {'ifplayer.html','ifeditor.html','Runtime','Story','Style','media','Authoring','Server'} <= {p.name for p in root.iterdir()}
    assert (root/'Runtime/Engine').is_dir()
    assert not [p for p in root.rglob('*.py') if root/'Server' not in p.parents]

def test_update_data_product_is_editor_capable(tmp_path,monkeypatch):
    repo=_repo(tmp_path); _stage_one(repo,monkeypatch)
    product=product_staging_root(repo)/'Products'/SID
    assert {'ifplayer.html','ifeditor.html','Runtime','Story','Style','Media','Authoring','Server'} <= {p.name for p in product.iterdir()}
    assert (product/'Story/story.z8').read_bytes()==b'Z8'
    assert not (product/'Story/marker.txt').exists()
    assert (product/'Story/world_svg.svg').is_file()
    # Other authored stories must not leak into Dracula's injected Story closure.
    assert not (product/'Story/Stories').exists()
    assert "CINTERFORGE_IF_AUTHORING_BASE" in (product/'Runtime/Engine/ifplayer_bootstrap.js').read_text()

def test_pack_is_player_closure_only(tmp_path,monkeypatch):
    repo=_repo(tmp_path); _stage_one(repo,monkeypatch); build_if_packs.build(repo)
    pack=packs_root(repo)/SID
    assert {p.name for p in pack.iterdir()}=={'ifplayer.html','Runtime','Story','Style','Media'}
    assert not (pack/'Server').exists() and not (pack/'Authoring').exists() and not (pack/'ifeditor.html').exists()
    assert not list(pack.rglob('*.py'))
    assert 'CINTERFORGE_IF_AUTHORING_BASE' not in (pack/'Runtime/Engine/ifplayer_bootstrap.js').read_text()

def test_player_entry_uses_only_play_roots():
    root=Path(stage_if_story_products.__file__).resolve().parents[1]/'ifplayer'
    html=(root/'ifplayer.html').read_text()
    assert 'Authoring/' not in html and 'Server/' not in html
    assert '/rpg/' not in html
    for required in ('Style/','Runtime/Engine/','Runtime/'):
        assert required in html

def test_cinter_accepts_data_driven_title_without_shell_whitelist():
    repo=Path(stage_if_story_products.__file__).resolve().parents[3]
    text=(repo/'Cinter').read_text()
    assert 'cca|zork1|zork2|zork3|frobozz|all|linux' not in text
    assert '-m cinter.ifplayer.Server.engine.ifplayer "$title"' in text

def test_launcher_consumes_staged_product_and_opens_editor():
    root=Path(stage_if_story_products.__file__).resolve().parents[1]/'ifplayer'
    text=(root/'Server/engine/ifplayer.py').read_text()
    assert 'ProductStaging' in text and 'Products' in text
    assert 'runtime_output_dir / "ifeditor.html"' in text
    assert 'cinter.ifplayer.Runtime.runtime_staging' not in text

def test_direct_pack_builder_script_imports():
    script=Path(build_if_packs.__file__).resolve()
    r=subprocess.run([sys.executable,str(script),'--help'],text=True,capture_output=True)
    assert r.returncode==0, r.stderr
