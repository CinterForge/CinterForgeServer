from pathlib import Path
HERE=Path(__file__).resolve().parent.parent

def test_setup_installs_independently_published_story_packs():
    sh=(HERE/'setup_cinterforge.sh').read_text(encoding='utf-8')
    ps=(HERE/'setup_cinterforge.ps1').read_text(encoding='utf-8')
    assert 'ensure_interactive_fiction_story_packs' in sh
    assert 'interactive-fiction/story-packs' in sh
    assert 'install-r2' in sh
    assert 'Ensure-InteractiveFictionStoryPacks' in ps
    assert 'interactive-fiction/story-packs' in ps
    assert 'install-r2' in ps

def test_ifplayer_prefers_complete_installed_story_pack():
    source=(HERE.parent/'ifplayer/Server/engine/ifplayer.py').read_text(encoding='utf-8')
    checked=source.index('checked_in_project =')
    installed=source.index('installed_story = project_root_for_story_id(story_id) / "Play" / "Story"', checked)
    assert checked < installed
    block=source[installed:source.index('product_story =', installed)]
    assert '_resolve_frozen_world_files(installed_story)' in block
    assert 'Using installed story Pack because no Project runtime exists' in block

def test_remote_story_pack_install_materializes_frozen_story(tmp_path):
    import hashlib, json, tarfile
    import build_if_story_pack_bundle as bundle
    starter=tmp_path/'starter'
    (starter/'ifplayer.html').parent.mkdir(parents=True,exist_ok=True); (starter/'ifplayer.html').write_text('player')
    for name in ('Runtime','Style','Media'):
        (starter/name).mkdir()
    remote=tmp_path/'remote'; remote.mkdir(); sid='STORY-Test'
    payload=tmp_path/'payload'/sid/'Play'/'Story'; payload.mkdir(parents=True)
    source=tmp_path/'payload'/sid/'Source'; source.mkdir(parents=True); (source/'story.inf').write_text('fixture source')
    for name,data in {
        'story.z3':b'\\x03fixture','canonical_graph.json':b'{}','dungeon_map.json':b'{}',
        'world_gltf.gltf':b'{}','world_svg.svg':b'<svg/>',
    }.items(): (payload/name).write_bytes(data)
    (tmp_path/'payload'/sid/'story_pack_delta.json').write_text(json.dumps({'schema':bundle.SCHEMA,'story_id':sid,'files':[]}))
    archive=remote/f'{sid}.tar.gz'
    with tarfile.open(archive,'w:gz') as tf: tf.add(tmp_path/'payload'/sid,arcname=sid)
    sha=hashlib.sha256(archive.read_bytes()).hexdigest()
    (remote/'manifest.json').write_text(json.dumps({'schema':bundle.SCHEMA,'packs':[{'story_id':sid,'archive':archive.name,'sha256':sha}]}))
    result=bundle.install_remote(remote.as_uri(),tmp_path/'cache',tmp_path/'packs',starter)
    assert result['packs']==[sid]
    assert (tmp_path/'packs'/sid/'Play'/'Story'/'canonical_graph.json').is_file()
    assert (tmp_path/'packs'/sid/'Play'/'Story'/'world_gltf.gltf').is_file()
    assert (tmp_path/'packs'/sid/'Source'/'story.inf').is_file()


def test_setup_story_pack_r2_install_is_manifest_addressed_not_list_based():
    ps1 = (HERE / "setup_cinterforge.ps1").read_text(encoding="utf-8")
    sh = (HERE / "setup_cinterforge.sh").read_text(encoding="utf-8")
    assert 'install-r2 --config $IfConfig --provider $IfProvider --prefix $IfStoryPrefix' in ps1
    assert 'download-sync --config $IfConfig --provider $IfProvider --prefix $IfStoryPrefix' not in ps1
    assert 'install-r2 --config "$if_config" --provider "$if_provider" --prefix "$if_story_prefix"' in sh
    assert 'download-sync --config "$if_config" --provider "$if_provider" --prefix "$if_story_prefix"' not in sh


def test_story_pack_publish_validates_distribution_before_upload():
    publish=(HERE/'interactiveFiction/publish_interactive_fiction.py').read_text(encoding='utf-8')
    build_call=publish.index('"build", "--root"')
    validate_call=publish.index('"validate-bundle", "--bundle-root"', build_call)
    upload_call=publish.index('"upload-sync"', validate_call)
    assert build_call < validate_call < upload_call

def test_story_pack_r2_installer_fetches_manifest_without_remote_listing():
    source=(HERE/'interactiveFiction/build_if_story_pack_bundle.py').read_text(encoding='utf-8')
    block=source[source.index('def install_r2('):source.index('def install_remote(')]
    assert "fetch('manifest.json')" in block
    assert "r2._request(cfg,'GET',key=key)" in block
    assert '_list_remote' not in block


def test_story_pack_round_trip_installs_complete_editor_project(tmp_path):
    import json
    import build_if_story_pack_bundle as bundle

    sid = 'STORY-EditorRoundTrip'
    projects = tmp_path / 'projects'
    project = projects / sid
    starter = tmp_path / 'starter'
    output = tmp_path / 'bundle'
    installed = tmp_path / 'installed'

    (starter / 'ifplayer.html').parent.mkdir(parents=True, exist_ok=True)
    (starter / 'ifplayer.html').write_text('player', encoding='utf-8')
    for name in ('Runtime', 'Style', 'Media'):
        (starter / name).mkdir()
        (starter / name / 'shared.txt').write_text(name, encoding='utf-8')

    (project / 'Source').mkdir(parents=True)
    (project / 'Source' / 'story.inf').write_text('Test story source', encoding='utf-8')
    (project / 'Data').mkdir()
    (project / 'Data' / 'world.json').write_text('{}', encoding='utf-8')
    (project / 'Story').mkdir()
    (project / 'Story' / 'story.z3').write_bytes(b'\\x03fixture')
    play = project / 'Play'
    play.mkdir()
    (play / 'index.html').write_text('player', encoding='utf-8')
    for name in ('Runtime', 'Style', 'Media'):
        (play / name).mkdir()
        (play / name / 'shared.txt').write_text(name, encoding='utf-8')
    (play / 'Story').mkdir()
    (play / 'Story' / 'canonical_graph.json').write_text('{}', encoding='utf-8')

    catalog = tmp_path / 'catalog.json'
    catalog.write_text(json.dumps({'items': [{'story_id': sid}]}), encoding='utf-8')

    bundle.build(projects, starter, output, catalog)
    bundle.install(output, installed, starter)

    destination = installed / sid
    assert (destination / 'Source' / 'story.inf').is_file()
    assert (destination / 'Data' / 'world.json').is_file()
    assert (destination / 'Story' / 'story.z3').is_file()
    assert (destination / 'Play' / 'index.html').is_file()
    assert (destination / 'Play' / 'Runtime' / 'shared.txt').is_file()
    assert not (destination / 'Play' / 'Source').exists()
    assert not (destination / 'Play' / 'Play').exists()
