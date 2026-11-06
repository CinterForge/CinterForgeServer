from __future__ import annotations

import concurrent.futures
from pathlib import Path


def test_asset_staging_survives_concurrent_writes_without_second_viewer_server(tmp_path):
    """Asset staging stays concurrent while IFPlayer owns only one HTTP origin."""
    from cinter.ifserver.assets import asset_command
    from cinter.ifserver.engine import ifplayer

    root = tmp_path / 'SVG'
    root.mkdir()
    source = tmp_path / 'source.jpg'
    source.write_bytes(b'jpeg-fixture-bytes')

    def stage(i: int):
        return asset_command._stage_file(source, root, cache_key=f'asset-{i}')

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = [future.result(timeout=5) for future in [pool.submit(stage, i) for i in range(80)]]
    assert len(results) == 80
    assert all(result.startswith('_ifplayer_assets/') for result in results)
    assert not hasattr(ifplayer, '_start_standalone_viewer_server')
    assert not hasattr(ifplayer, '_stop_standalone_viewer_server')


def test_presentation_control_server_is_the_single_viewer_origin():
    """The traversal server serves UI, RPG, shared assets, and staged presentation files."""
    root = Path(__file__).resolve().parents[3]
    server = (root / 'Server/engine/traversal/presentation.py').read_text()
    launcher = (root / 'Server' / 'engine' / 'ifplayer.py').read_text()
    rpg = (root / 'Runtime/Engine/Player/CIFPlayerRPG.js').read_text()

    assert 'if parsed.path.startswith("/Assets/")' in server
    assert 'if parsed.path == "/rpg" or parsed.path.startswith("/rpg/")' in server
    assert 'parsed.path == "/ifplayer.html"' in server
    assert 'parsed.path.startswith("/SVG/")' in server
    assert 'CINTERFORGE_IF_VIEWER_ROOT' in server
    assert '_start_standalone_viewer_server' not in launcher
    assert '_stop_standalone_viewer_server' not in launcher
    assert 'const origin=String(window.location?.origin||\'\')' in rpg
    assert 'return base ? `${base}/Assets/${clean}` : `/Assets/${clean}`;' in rpg
