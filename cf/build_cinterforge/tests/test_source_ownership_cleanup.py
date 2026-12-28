"""Source ownership contract after CFOS producer cleanup."""
from pathlib import Path

def test_if_runtime_owners():
    repo=Path(__file__).resolve().parents[3]
    workspace=repo.parent
    assert (repo/"cf/build_cinterforge/runtime/developer_runtime_bundle.py").is_file()
    assert not (repo/"cf/runtime/developer_runtime_bundle.py").exists()
    assert not (repo/"cf/ifserver/maintenance/tests/test_developer_runtime_bundle.py").exists()
    assert not (workspace/"CinterForgeOS/build/native/developer_runtime_bundle.py").exists()
    assert (workspace/"CinterForgeWebApp/tools/web_lifecycle/ifplayer/lifecycle.py").is_file()
    assert (workspace/"CinterForgeOS/build/creativeSuite/shared/upstream_catalog.py").is_file() # OS installers belong to OS


def test_converter_content_pack_project_authority(monkeypatch, tmp_path):
    """CSV and pack artwork are editable Builds/Converter project inputs."""
    from cf.io import CinterIO
    from cf.ifserver.assets.asset_migration_path import (
        asset_migration_csv, content_packs_root,
    )

    builds = tmp_path / "Builds"
    monkeypatch.setattr(CinterIO, "cinterforgeBuildsRootPath", lambda repo_root=None: builds)
    project = builds / "Assets" / "ContentPacks"
    assert content_packs_root() == project
    # A missing spreadsheet must never fall back to an outdated WebApp/static copy.
    try:
        asset_migration_csv()
    except FileNotFoundError as exc:
        assert str(project) in str(exc)
    else:
        raise AssertionError("missing project spreadsheet was silently substituted")

    csv = project / "assets" / "AssetMigration.csv"
    csv.parent.mkdir(parents=True)
    csv.write_text("Asset Name,Pack Name\nExample,Wild Kingdom\n", encoding="utf-8")
    assert asset_migration_csv() == csv

    for path in (
        Path(__file__).parents[2] / "ifserver/assets/asset_command.py",
        Path(__file__).parents[2] / "ifserver/assets/asset_migration_commands.py",
    ):
        assert "content_packs_root()" in path.read_text(encoding="utf-8")
        assert '"ifplayer" / "Media" / "content-packs"' not in path.read_text(encoding="utf-8")


def test_converter_owns_single_asset_gallery():
    workspace = Path(__file__).resolve().parents[4]
    converter = workspace / 'CinterForgeConverter/api/asset_gallery.py'
    assert converter.is_file()
    for name in ('asset_command.py', 'asset_migration_commands.py'):
        server_source = workspace / 'CinterForgeServer/cf/ifserver/assets' / name
        text = server_source.read_text(encoding='utf-8')
        assert 'generate_asset_gallery()' in text
        assert 'cdn.babylonjs.com' not in text, 'Gallery HTML must not live in Server'
        assert 'AssetGallery.html' not in text, 'Server must delegate instead of rendering'
