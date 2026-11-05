import os
from pathlib import Path

from cinter.build_cinterforge.interactiveFiction import build_if_story_pack_bundle as story_packs


def test_replace_directory_removes_read_only_retired_git_files(tmp_path):
    destination = tmp_path / 'STORY-Zork-I'
    git_pack = destination / 'Source' / 'Repository' / 'zork1' / '.git' / 'objects' / 'pack'
    git_pack.mkdir(parents=True)
    read_only = git_pack / 'pack-test.idx'
    read_only.write_bytes(b'git-index')
    read_only.chmod(0o444)

    staged = tmp_path / 'installing'
    staged.mkdir()
    (staged / 'new.txt').write_text('replacement')

    story_packs._replace_directory(staged, destination)

    assert (destination / 'new.txt').read_text() == 'replacement'
    assert not staged.exists()
    assert not any(path.name.startswith('_cf_r_') for path in tmp_path.iterdir())


def test_unique_sibling_never_deletes_existing_recovery_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(os, 'getpid', lambda: 0x1234)
    destination = tmp_path / 'STORY-Zork-I'
    existing = tmp_path / '_cf_r_1234'
    existing.mkdir()
    marker = existing / 'keep.txt'
    marker.write_text('recovery')

    candidate = story_packs._unique_sibling(destination, 'retired')

    assert candidate == tmp_path / '_cf_r_1234_1'
    assert marker.read_text() == 'recovery'
