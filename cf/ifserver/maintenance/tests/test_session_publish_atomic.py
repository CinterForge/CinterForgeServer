import errno
from pathlib import Path

from cinter.ifserver.engine import ifplayer


def test_publish_generated_session_replaces_live_without_rmtree_live(tmp_path, monkeypatch):
    live = tmp_path / "STORY-Dracula"
    staged = tmp_path / ".STORY-Dracula.staging-test"
    live.mkdir(); (live / "old.txt").write_text("old", encoding="utf-8")
    staged.mkdir(); (staged / "new.txt").write_text("new", encoding="utf-8")
    real_rmtree = ifplayer.shutil.rmtree
    removed = []

    def guarded(path, *args, **kwargs):
        candidate = Path(path).resolve()
        assert candidate != live.resolve(), "live IFPlayer session must never be deleted in place"
        removed.append(candidate)
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(ifplayer.shutil, "rmtree", guarded)
    ifplayer._publish_generated_session(staged, live)

    assert (live / "new.txt").read_text(encoding="utf-8") == "new"
    assert not (live / "old.txt").exists()
    assert removed and all(path.name.startswith("~r") for path in removed)


def test_detached_session_cleanup_retries_only_enotempty(tmp_path, monkeypatch):
    target = tmp_path / "retired"
    target.mkdir(); (target / "x").write_text("x", encoding="utf-8")
    real_rmtree = ifplayer.shutil.rmtree
    calls = 0

    def flaky(path, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(ifplayer.shutil, "rmtree", flaky)
    ifplayer._rmtree_generated_session_strict(target, attempts=2, delay=0)
    assert calls == 2
    assert not target.exists()


def test_detached_session_cleanup_does_not_hide_other_errors(tmp_path, monkeypatch):
    target = tmp_path / "retired"
    target.mkdir()

    def denied(path, *args, **kwargs):
        raise PermissionError(errno.EACCES, "denied", str(path))

    monkeypatch.setattr(ifplayer.shutil, "rmtree", denied)
    try:
        ifplayer._rmtree_generated_session_strict(target, attempts=20, delay=0)
    except PermissionError:
        pass
    else:
        raise AssertionError("non-ENOTEMPTY errors must fail loudly")
