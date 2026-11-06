from __future__ import annotations

import json
from pathlib import Path

from cinter.ifserver.assets.asset_command import execute_asset_command


def _saved_file(root: Path, rel: str, payload: bytes = b'asset-bytes') -> Path:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return target


def test_saved_file_stages_to_relative_presentation_url(tmp_path, monkeypatch):
    assets = tmp_path / 'Builds' / 'Assets'
    presentation = tmp_path / 'Runtime' / 'SVG'
    presentation.mkdir(parents=True)
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    source = _saved_file(assets, 'Objects/lantern/lantern.glb', b'glb-test')

    result = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'Objects/lantern/lantern.glb'},
        presentation_dir=presentation,
    )

    assert result['ok'] is True
    url = result['url']
    assert url.startswith('_ifplayer_assets/')
    assert '://' not in url
    staged = presentation / url
    assert staged.read_bytes() == source.read_bytes()


def test_stage_cache_is_stable_until_source_changes(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    presentation = tmp_path / 'SVG'
    presentation.mkdir(parents=True)
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    source = _saved_file(assets, 'Objects/chair/chair.glb', b'one')

    first = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'Objects/chair/chair.glb'},
        presentation_dir=presentation,
    )['url']
    second = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'Objects/chair/chair.glb'},
        presentation_dir=presentation,
    )['url']
    assert second == first

    source.write_bytes(b'two-two')
    third = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'Objects/chair/chair.glb'},
        presentation_dir=presentation,
    )['url']
    assert third != first
    assert (presentation / third).read_bytes() == b'two-two'



def test_search_command_routes_without_browser_asset_gets(tmp_path, monkeypatch):
    import cinter.ifserver.assets.asset_library as library
    monkeypatch.setattr(library, 'search_3d', lambda text, limit=120: {
        'kind': '3d',
        'results': [
            {'id': 'abe', 'name': 'Abe'},
            {'id': 'xbot', 'name': 'X Bot'},
        ],
    })
    result = execute_asset_command(
        {'operation': 'search', 'provider': 'library', 'kind': '3d', 'q': '', 'limit': 10000},
        presentation_dir=tmp_path / 'SVG',
    )
    assert result['ok'] is True
    assert [row['id'] for row in result['results']] == ['abe', 'xbot']


def test_pd12m_truncated_jpeg_thumbnail_is_recovered(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from cinter.ifserver.assets import asset_library

    source = BytesIO()
    Image.new('RGB', (64, 64), (120, 80, 40)).save(source, 'JPEG', quality=90)
    data = source.getvalue()
    # Remove enough trailing bytes to trigger Pillow's normal truncated-file
    # exception while retaining a decodable image body.
    truncated = data[:-24]

    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit=-1): return truncated

    storage = tmp_path / 'Storage'
    monkeypatch.setattr(asset_library, '_storage_root', lambda: storage)
    monkeypatch.setattr(asset_library, '_image_record', lambda _sample_id: ('https://example.invalid/test.jpg', 'image/jpeg'))
    monkeypatch.setattr(asset_library, 'urlopen', lambda *args, **kwargs: Response())

    thumbnail = asset_library.image_thumbnail('truncated-sample')
    assert thumbnail.is_file() and thumbnail.stat().st_size > 0
    with Image.open(thumbnail) as decoded:
        decoded.load()
        assert decoded.mode == 'RGB'
        assert decoded.width <= 512 and decoded.height <= 512


def test_every_binary_asset_origin_stages_relative(tmp_path, monkeypatch):
    """Objaverse/PD12M/Mixamo/Saved bytes all cross the same relative staging boundary."""
    import cinter.ifserver.assets.asset_library as library
    import cinter.ifserver.assets.objaverse as objaverse
    import cinter.ifserver.assets.asset_management as management

    presentation = tmp_path / 'Runtime' / 'Frobozz' / 'SVG'
    presentation.mkdir(parents=True)
    sources = {}
    for name in ('preview.glb', 'obj.glb', 'obj.jpg', 'pd.jpg', 'saved.glb', 'anim.glb'):
        path = tmp_path / name
        path.write_bytes((name + '-bytes').encode())
        sources[name] = path

    monkeypatch.setattr(library, 'preview_asset_path', lambda kind, asset_id: sources['preview.glb'])
    monkeypatch.setattr(objaverse, 'model_path', lambda uid: sources['obj.glb'])
    monkeypatch.setattr(objaverse, 'thumbnail_path', lambda uid: sources['obj.jpg'])
    monkeypatch.setattr(library, 'image_thumbnail', lambda sample_id: sources['pd.jpg'])
    monkeypatch.setattr(management, 'resolve_saved', lambda rel: sources['saved.glb'])
    monkeypatch.setattr(library, 'saved_animation_preview_path', lambda rel: sources['anim.glb'])

    cases = [
        {'resource':'preview-model','kind':'3d','id':'char'},
        {'resource':'objaverse-model','id':'obj'},
        {'resource':'objaverse-thumb','id':'obj'},
        {'resource':'image-thumb','id':'img'},
        {'resource':'saved-file','path':'Objects/chair/chair.glb'},
        {'resource':'saved-runtime-animation','path':'Animations/walk/walk.fbx'},
    ]
    for row in cases:
        result = execute_asset_command({'operation':'stage', **row}, presentation_dir=presentation)
        assert result['ok'] is True
        assert result['url'].startswith('_ifplayer_assets/')
        assert '://' not in result['url']
        assert (presentation / result['url']).is_file()


def test_concurrent_same_stage_target_is_race_safe(tmp_path):
    import concurrent.futures
    from cinter.ifserver.assets.asset_command import _stage_file

    source = tmp_path / 'source.bin'
    source.write_bytes(b'x' * 100_000)
    presentation = tmp_path / 'SVG'
    presentation.mkdir()
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        urls = list(pool.map(lambda _i: _stage_file(source, presentation, cache_key='same'), range(80)))
    assert len(set(urls)) == 1
    assert (presentation / urls[0]).read_bytes() == source.read_bytes()
    assert not list((presentation / '_ifplayer_assets').glob('*.tmp'))


def test_pd12m_invalid_cached_thumbnail_is_repaired(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image
    from cinter.ifserver.assets import asset_library

    storage = tmp_path / 'Storage'
    monkeypatch.setattr(asset_library, '_storage_root', lambda: storage)
    monkeypatch.setattr(asset_library, '_image_record', lambda _sid: ('https://example.invalid/image.jpg', 'image/jpeg'))
    cache = storage / 'PD12M' / 'Thumbnails'
    cache.mkdir(parents=True)
    sample_id = 'poisoned-cache'
    target = cache / f"{asset_library.hashlib.sha256(sample_id.encode()).hexdigest()[:24]}.jpg"
    target.write_bytes(b'not-a-jpeg-left-by-an-old-failed-build')

    raw = BytesIO()
    Image.new('RGB', (48, 32), (20, 40, 60)).save(raw, 'JPEG')
    clean = raw.getvalue()
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit=-1): return clean
    monkeypatch.setattr(asset_library, 'urlopen', lambda *args, **kwargs: Response())

    repaired = asset_library.image_thumbnail(sample_id)
    with Image.open(repaired) as image:
        image.load()
        assert image.size == (48, 32)



def test_objaverse_thumbnail_tries_annotation_candidates_with_browser_headers(tmp_path, monkeypatch):
    import json
    import sqlite3
    import urllib.error
    from cinter.ifserver.assets import objaverse

    class Asset(dict):
        def __getitem__(self, key): return dict.__getitem__(self, key)

    asset = Asset(
        thumbnail_url='https://media.sketchfab.com/first.jpeg',
        raw_json=json.dumps({'thumbnails': {'images': [
            {'url':'https://media.sketchfab.com/first.jpeg','width':512},
            {'url':'https://media.sketchfab.com/second.jpeg','width':256},
        ]}}),
    )
    monkeypatch.setattr(objaverse, '_asset', lambda _uid: asset)
    monkeypatch.setattr(objaverse, 'output_dir', lambda: tmp_path)
    seen=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit=-1): return b'jpeg-ish-bytes'
    def fake_urlopen(request, timeout=0):
        seen.append((request.full_url, dict(request.header_items())))
        if request.full_url.endswith('first.jpeg'):
            raise urllib.error.HTTPError(request.full_url, 403, 'Forbidden', {}, None)
        return Response()
    monkeypatch.setattr(objaverse.urllib.request, 'urlopen', fake_urlopen)
    monkeypatch.setattr(objaverse.time, 'sleep', lambda _seconds: None)

    path = objaverse.thumbnail_path('asset-1')
    assert path and path.read_bytes() == b'jpeg-ish-bytes'
    assert [row[0] for row in seen] == [
        'https://media.sketchfab.com/first.jpeg',
        'https://media.sketchfab.com/second.jpeg',
    ]
    headers = {k.lower(): v for k, v in seen[0][1].items()}
    assert 'mozilla/5.0' in headers['user-agent'].lower()
    assert headers['referer'] == 'https://sketchfab.com/'
    assert headers['accept'].startswith('image/')


def test_objaverse_thumbnail_retries_same_provider_url_before_giving_up(tmp_path, monkeypatch):
    from cinter.ifserver.assets import objaverse

    monkeypatch.setattr(objaverse, 'output_dir', lambda: tmp_path)
    monkeypatch.setattr(objaverse.time, 'sleep', lambda _seconds: None)
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit=-1): return b'working-thumbnail'
    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        if len(calls) < 4:
            raise TimeoutError('temporary thumbnail failure')
        return Response()
    monkeypatch.setattr(objaverse.urllib.request, 'urlopen', fake_urlopen)

    path=objaverse._download_thumbnail('retry-asset','https://media.sketchfab.com/retry.jpeg')
    assert path and path.read_bytes()==b'working-thumbnail'
    assert calls==['https://media.sketchfab.com/retry.jpeg']*4



def test_objaverse_thumbnail_retries_transient_http_errors(tmp_path, monkeypatch):
    import urllib.error
    from cinter.ifserver.assets import objaverse

    monkeypatch.setattr(objaverse, 'output_dir', lambda: tmp_path)
    monkeypatch.setattr(objaverse.time, 'sleep', lambda _seconds: None)
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self, _limit=-1): return b'working-thumbnail'
    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        if len(calls) < 4:
            raise urllib.error.HTTPError(request.full_url, 500, 'Internal Server Error', {}, None)
        return Response()
    monkeypatch.setattr(objaverse.urllib.request, 'urlopen', fake_urlopen)

    path=objaverse._download_thumbnail('retry-http-asset','https://media.sketchfab.com/retry-http.jpeg')
    assert path and path.read_bytes()==b'working-thumbnail'
    assert calls==['https://media.sketchfab.com/retry-http.jpeg']*4





def test_missing_objaverse_thumbnail_is_optional_and_marks_ifplayer_log_active(tmp_path, monkeypatch):
    import cinter.ifserver.assets.objaverse as objaverse
    monkeypatch.delenv('CINTERFORGE_IF_LOG_ACTIVE', raising=False)
    monkeypatch.setattr(objaverse, 'thumbnail_path', lambda uid: None)

    result = execute_asset_command(
        {'operation': 'stage', 'resource': 'objaverse-thumb', 'id': 'missing-thumb'},
        presentation_dir=tmp_path / 'SVG',
    )

    assert result == {'ok': True, 'available': False, 'url': ''}
    assert __import__('os').environ['CINTERFORGE_IF_LOG_ACTIVE'] == '1'

def test_objaverse_thumbnail_policy_is_current():
    import cinter.ifserver.assets.objaverse as objaverse
    assert objaverse.THUMBNAIL_POLICY_VERSION == 2


def test_saved_thumb_recovers_objaverse_provider_thumbnail_and_updates_manifest(tmp_path, monkeypatch):
    import json
    import cinter.ifserver.assets.asset_management as management
    import cinter.ifserver.assets.objaverse as objaverse

    root = tmp_path / 'Builds' / 'Assets'
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(root))
    folder = root / 'Objects' / 'rare_coins'
    folder.mkdir(parents=True)
    model = folder / 'rare_coins.glb'
    model.write_bytes(b'glb')
    manifest = {
        'schema': management.LIBRARY_SCHEMA,
        'name': 'rare coins',
        'category': 'Objects',
        'subgroup': '',
        'default_version': 'rare_coins.glb',
        'versions': [{
            'file': 'rare_coins.glb',
            'provider': 'objaverse',
            'kind': '3d',
            'asset_id': 'obj-123',
            'metadata': {},
        }],
    }
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    provider_thumb = tmp_path / 'provider.jpg'
    provider_thumb.write_bytes(b'jpg-bytes')
    monkeypatch.setattr(objaverse, 'thumbnail_path', lambda uid: provider_thumb if uid == 'obj-123' else None)

    presentation = tmp_path / 'Runtime' / 'SVG'
    presentation.mkdir(parents=True)
    result = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-thumb', 'path': 'Objects/rare_coins/rare_coins.glb'},
        presentation_dir=presentation,
    )

    assert result['ok'] is True and result['url'].startswith('_ifplayer_assets/')
    recovered = folder / 'rare_coins.thumb.jpg'
    assert recovered.read_bytes() == b'jpg-bytes'
    updated = json.loads((folder / 'manifest.json').read_text())
    assert updated['versions'][0]['thumbnail_file'] == 'rare_coins.thumb.jpg'


def test_save_generated_saved_thumbnail_updates_manifest(tmp_path, monkeypatch):
    import base64
    from cinter.ifserver.assets import asset_management as management
    from cinter.ifserver.assets.asset_command import execute_asset_command

    root = tmp_path / 'Assets'
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(root))
    folder = root / 'Objects' / 'note'
    folder.mkdir(parents=True)
    model = folder / 'note.glb'
    model.write_bytes(b'glb')
    manifest = {
        'schema': management.LIBRARY_SCHEMA,
        'name': 'note',
        'category': 'Objects',
        'subgroup': '',
        'default_version': 'note.glb',
        'versions': [{
            'file': 'note.glb',
            'provider': 'objaverse',
            'kind': '3d',
            'asset_id': 'obj-note',
            'metadata': {},
        }],
    }
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    payload = base64.b64encode(b'generated-jpeg').decode('ascii')
    result = execute_asset_command(
        {'operation': 'save-saved-thumbnail', 'path': 'Objects/note/note.glb', 'data_url': f'data:image/jpeg;base64,{payload}'},
        presentation_dir=tmp_path / 'Runtime' / 'SVG',
    )
    assert result['ok'] is True
    assert result['thumbnail_path'] == 'Objects/note/note.thumb.jpg'
    assert (folder / 'note.thumb.jpg').read_bytes() == b'generated-jpeg'
    updated = json.loads((folder / 'manifest.json').read_text())
    assert updated['versions'][0]['thumbnail_file'] == 'note.thumb.jpg'


def test_saved_file_disappearing_after_listing_is_non_exceptional(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    presentation = tmp_path / 'SVG'
    presentation.mkdir(parents=True)
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))

    result = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'Objects/note/note.glb'},
        presentation_dir=presentation,
    )
    assert result['ok'] is True
    assert result['available'] is False
    assert result['url'] == ''




def test_saved_blockify_gltf_stages_companion_dependencies(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    presentation = tmp_path / 'SVG'
    presentation.mkdir(parents=True)
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    folder = assets / 'TestingGrounds' / 'UCI-TEST' / 'block_96'
    folder.mkdir(parents=True)
    (folder / 'model.bin').write_bytes(b'blockify-buffer')
    (folder / 'albedo.png').write_bytes(b'blockify-texture')
    (folder / 'asset_block.gltf').write_text(json.dumps({
        'asset': {'version': '2.0'},
        'buffers': [{'uri': 'model.bin', 'byteLength': 15}],
        'images': [{'uri': 'albedo.png'}],
    }))

    result = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'TestingGrounds/UCI-TEST/block_96/asset_block.gltf'},
        presentation_dir=presentation,
    )

    assert result['ok'] is True
    staged_gltf = presentation / result['url']
    assert staged_gltf.is_file()
    assert staged_gltf.parent.joinpath('model.bin').read_bytes() == b'blockify-buffer'
    assert staged_gltf.parent.joinpath('albedo.png').read_bytes() == b'blockify-texture'


def test_saved_blockify_gltf_stage_url_changes_when_companion_buffer_changes(tmp_path, monkeypatch):
    assets = tmp_path / 'Assets'
    presentation = tmp_path / 'SVG'
    presentation.mkdir(parents=True)
    monkeypatch.setenv('CINTERFORGE_ASSETS_ROOT', str(assets))
    folder = assets / 'TestingGrounds' / 'UCI-TEST' / 'block_96'
    folder.mkdir(parents=True)
    gltf = folder / 'asset_block.gltf'
    buffer = folder / 'model.bin'
    gltf.write_text(json.dumps({'asset': {'version': '2.0'}, 'buffers': [{'uri': 'model.bin', 'byteLength': 3}]}))
    buffer.write_bytes(b'one')
    first = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'TestingGrounds/UCI-TEST/block_96/asset_block.gltf'},
        presentation_dir=presentation,
    )['url']
    buffer.write_bytes(b'two-two')
    second = execute_asset_command(
        {'operation': 'stage', 'resource': 'saved-file', 'path': 'TestingGrounds/UCI-TEST/block_96/asset_block.gltf'},
        presentation_dir=presentation,
    )['url']
    assert second != first
    assert (presentation / second).parent.joinpath('model.bin').read_bytes() == b'two-two'
