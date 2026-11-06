from __future__ import annotations
import json, tempfile
from pathlib import Path
from unittest.mock import patch

from cinter.ifserver.assets import asset_management as am
from cinter.ifserver.data import world_data as wd






def test_cloud_authority_is_not_reconciled_against_local_cache():
    source=Path(wd.__file__).read_text(encoding='utf-8')
    apply=source[source.index('def apply_to_graph('):source.index('def save_editable(',source.index('def apply_to_graph('))]
    available=source[source.index('def available_assignment_datasets('):source.index('def available_object_datasets(',source.index('def available_assignment_datasets('))]
    assert 'reconcile_assignment_datasets(datasets)' not in apply
    assert '_asset_library_assignment_index()' not in available
    assert 'reconcile_assignment_datasets(bundle' not in available


def test_launch_and_build_do_not_stage_or_validate_local_asset_bytes():
    here=Path(__file__).resolve().parents[3]
    server=(here/'Server/engine/ifplayer.py').read_text(encoding='utf-8')
    stage=(here.parent/'build_cinterforge/interactiveFiction/stage_if_story_products.py').read_text(encoding='utf-8')
    static=server[server.index('def _stage_static_browser_runtime('):server.index('def _refresh_code_project_assets_view(',server.index('def _stage_static_browser_runtime('))]
    assert 'shared_assets / "Animations" / "Default"' not in static
    assert 'regression_world = shared_assets' not in static
    assert 'shutil.copytree(source_dir, svg / "Assets"' not in static
    assert 'reconcile_assignment_datasets(world_payload)' not in stage


def test_collaboration_transports_worlddata_not_asset_bytes():
    sync=(Path(__file__).resolve().parents[2]/'assets/collaboration_sync.py').read_text(encoding='utf-8')
    body=sync[sync.index('def _dataset()'):sync.index('def _sync_now_unlocked',sync.index('def _dataset()'))]
    assert "'ifstarter'" in body
    assert "'assets'" not in body.casefold()


def test_project_open_provenance_never_publishes_asset_bytes():
    source=Path(wd.__file__).read_text(encoding='utf-8')
    reconcile=source[source.index('def _reconcile_legacy_asset_provenance('):source.index('def _recover_missing_assignments_from_legacy_assets(',source.index('def _reconcile_legacy_asset_provenance('))]
    assert '_publish_managed_asset_folder' not in reconcile
    assert '_run_cloudflare' not in reconcile
    assert '_legacy_asset_provenance_for_path' not in reconcile
    assert '_asset_library_assignment_index' not in reconcile




def test_runtime_asset_reads_are_direct_cloudflare_only():
    here=Path(__file__).resolve().parents[3]
    runtime=(here/'Runtime/Engine/Play/CIFRuntime.js').read_text(encoding='utf-8')
    asset_url=(here/'Runtime/Engine/Asset/CIFAssetRuntime.js').read_text(encoding='utf-8')
    loader=(here/'Runtime/Engine/Asset/CIFAssetLoader.js').read_text(encoding='utf-8')
    command=(Path(__file__).resolve().parents[2]/'assets/asset_command.py').read_text(encoding='utf-8')
    forbidden='recover' + '-world-asset'
    assert forbidden not in runtime
    assert forbidden not in asset_url
    assert forbidden not in loader
    assert forbidden not in command
    staged=runtime[runtime.index('static async stagedAssetUrl('):runtime.index('static cinterGameKey(', runtime.index('static async stagedAssetUrl('))]
    assert 'return CIFRuntime.requestAsset(managedPath);' in staged
    assert 'const loadUrl = resolved;' in loader


def test_asset_manifest_migrates_legacy_absolute_asset_paths_on_write():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'; folder.mkdir(parents=True)
        (folder/'Thing.glb').write_bytes(b'glb')
        manifest={'name':'Thing','versions':[{'file':'Thing.glb','metadata':{'legacy_path':'/Users/pete/Source/Cinter/CinterForge/Builds/InteractiveFiction/Assets/Objects/Thing/Thing.glb'}}]}
        am._write_manifest(folder,manifest)
        written=json.loads((folder/'manifest.json').read_text())
        assert written['versions'][0]['metadata']['legacy_path']=='Objects/Thing/Thing.glb'
        assert '/Users/' not in (folder/'manifest.json').read_text()


def test_asset_manifest_rejects_unmappable_absolute_filesystem_paths_on_write():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'
        manifest={'name':'Thing','versions':[{'file':'Thing.glb','metadata':{'local_path':'/Users/pete/source/Thing.glb'}}]}
        try:
            am._write_manifest(folder,manifest)
        except ValueError as exc:
            assert 'unmappable absolute filesystem path' in str(exc)
        else:
            raise AssertionError('unmappable absolute POSIX path was written to asset manifest')
        assert not (folder/'manifest.json').exists()


def test_asset_manifest_allows_relative_paths_and_provenance_urls():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'; folder.mkdir(parents=True)
        (folder/'Thing.glb').write_bytes(b'glb')
        manifest={'name':'Thing','versions':[{'file':'Thing.glb','metadata':{'source_url':'https://example.invalid/models/thing','sidecar':'textures/diffuse.png'}}]}
        am._write_manifest(folder,manifest)
        written=json.loads((folder/'manifest.json').read_text())
        assert written['versions'][0]['file']=='Thing.glb'
        assert written['versions'][0]['metadata']['sidecar']=='textures/diffuse.png'
        assert written['versions'][0]['metadata']['source_url'].startswith('https://')




def test_manifest_v1_is_readable_but_next_write_is_v2_and_relative():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'; folder.mkdir(parents=True)
        legacy={'name':'Thing','versions':[{'file':'Thing.glb','metadata':{'legacy_path':'/Users/pete/Builds/InteractiveFiction/Assets/Objects/Thing/Thing.glb'}}]}
        (folder/'manifest.json').write_text(json.dumps(legacy))
        loaded=am._load_manifest(folder)
        assert loaded.get('asset_reference_version') is None
        assert loaded['versions'][0]['metadata']['legacy_path'].startswith('/Users/')
        am._write_manifest(folder, loaded)
        written=json.loads((folder/'manifest.json').read_text())
        assert written['asset_reference_version']==2
        assert written['versions'][0]['metadata']['legacy_path']=='Objects/Thing/Thing.glb'


def test_manifest_v2_rejects_absolute_reference_on_read():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'; folder.mkdir(parents=True)
        bad={'asset_reference_version':2,'name':'Thing','versions':[{'file':'Thing.glb','metadata':{'legacy_path':'/Users/pete/Thing.glb'}}]}
        (folder/'manifest.json').write_text(json.dumps(bad))
        try:
            am._load_manifest(folder)
        except ValueError as exc:
            assert 'absolute filesystem path' in str(exc)
        else:
            raise AssertionError('v2 manifest accepted an absolute filesystem path')


def test_manifest_rejects_unknown_future_asset_reference_version():
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td)/'Assets'/'Objects'/'Thing'; folder.mkdir(parents=True)
        (folder/'manifest.json').write_text(json.dumps({'asset_reference_version':3,'name':'Thing','versions':[]}))
        try:
            am._load_manifest(folder)
        except ValueError as exc:
            assert 'unsupported asset_reference_version' in str(exc)
        else:
            raise AssertionError('future asset reference version was silently accepted')
