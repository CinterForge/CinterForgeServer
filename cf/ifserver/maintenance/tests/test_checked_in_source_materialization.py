from pathlib import Path


def test_code_workspace_materializes_acquired_source_as_real_checked_in_files():
    source = (Path(__file__).resolve().parents[2] / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    assert 'shutil.copytree(generated_root, checked_in_source, symlinks=False)' in source
    assert 'source_root = checked_in_source' in source
    assert 'Materialized acquired source into checked-in Project' in source
    assert 'link_dir(source_link, source_root)' not in source
    assert 'if checked_in_source.is_symlink()' in source
