from __future__ import annotations

from pathlib import Path

from cinter.build_cinterforge.interactiveFiction import build_if_packs


def test_scoped_build_does_not_enumerate_unrelated_launcher_projects(tmp_path, monkeypatch):
    staging = tmp_path / 'staging'
    products = staging / 'Products'
    product = products / 'STORY-Dracula'
    for name in ('Runtime', 'Story', 'Style', 'Media'):
        (product / name).mkdir(parents=True, exist_ok=True)
    (product / 'ifplayer.html').write_text('<html></html>\n', encoding='utf-8')
    engine = product / 'Runtime' / 'Engine'
    engine.mkdir(parents=True, exist_ok=True)
    (engine / 'ifplayer_bootstrap.js').write_text(
        'globalThis.CINTERFORGE_IF_AUTHORING_BASE = \"http://localhost\";\n',
        encoding='utf-8',
    )

    scratch = tmp_path / 'scratch'
    projects = tmp_path / 'Projects'

    monkeypatch.setattr(build_if_packs, 'product_staging_root', lambda _repo: staging)
    monkeypatch.setattr(build_if_packs, 'pack_build_root', lambda _repo: scratch)
    monkeypatch.setattr(build_if_packs, 'projects_root', lambda _repo: projects)
    monkeypatch.setattr(
        build_if_packs,
        'story_play_root',
        lambda _repo, story_id: projects / story_id / 'Play',
    )
    monkeypatch.setattr(
        build_if_packs,
        '_effective_registry',
        lambda _repo, _staging: [
            {'story_id': 'STORY-Dracula', 'alias': 'dracula', 'title': 'Dracula'}
        ],
    )
    monkeypatch.setattr(build_if_packs, '_validate_product', lambda _product, _sid: None)
    monkeypatch.setattr(build_if_packs, '_validate_pack', lambda _pack, _sid: None)

    import cinter.ifplayer.Server.data.project_catalog as project_catalog

    def fail_global_catalog_call(*_args, **_kwargs):
        raise AssertionError('scoped Project build touched the global launcher catalog')

    monkeypatch.setattr(project_catalog, 'editor_project_ids', fail_global_catalog_call)
    monkeypatch.setattr(project_catalog, 'sync_authored_thumbnails', fail_global_catalog_call)

    result = build_if_packs.build(tmp_path, 'dracula')

    assert result['target_story'] == 'STORY-Dracula'
    assert result['stories'] == 1
    assert (projects / 'STORY-Dracula' / 'Play' / 'index.html').is_file()
