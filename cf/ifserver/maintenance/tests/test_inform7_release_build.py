from pathlib import Path

from cinter.ifserver.maintenance import update_data


def test_official_inform_zblorb_build_runs_release_and_inblorb(tmp_path, monkeypatch):
    app = tmp_path / "Inform.app"
    macos = app / "Contents" / "MacOS"
    internal = app / "Contents" / "Resources" / "Internal"
    library = app / "Contents" / "Resources" / "Library" / "6.11"
    for directory in (macos, internal, library):
        directory.mkdir(parents=True, exist_ok=True)
    ni = macos / "ni"
    inform6 = macos / "inform6"
    inblorb = macos / "inblorb"
    for executable in (ni, inform6, inblorb):
        executable.write_text("fixture", encoding="utf-8")

    project = tmp_path / "Story.inform"
    (project / "Source").mkdir(parents=True)
    (project / "Source" / "story.ni").write_text('"Story" by Tester\n', encoding="utf-8")
    source_root = tmp_path / "source"
    source_root.mkdir()
    output = tmp_path / "Compiled" / "Story.zblorb"
    calls = []

    monkeypatch.setattr(update_data, "_install_inform7_dependencies", lambda *args, **kwargs: None)
    monkeypatch.setattr(update_data, "validate_zmachine", lambda path: {"path": str(path)})

    def fake_run(command, cwd=None, check=None, **kwargs):
        calls.append(list(command))
        if command[0] == str(ni):
            (project / "Build").mkdir(exist_ok=True)
            (project / "Build" / "auto.inf").write_text("fixture", encoding="utf-8")
            (project / "Release.blurb").write_text("fixture", encoding="utf-8")
        elif command[0] == str(inform6):
            Path(command[-1]).write_bytes(b"z8")
        elif command[0] == str(inblorb):
            Path(command[-1]).write_bytes(b"zblorb")

    monkeypatch.setattr(update_data, "run_process", fake_run)
    install = {"root": app, "ni": ni, "inform6": inform6, "inblorb": inblorb, "internal": internal}

    result = update_data._compile_inform7_official(source_root, project, output, install)

    assert result == output
    assert output.read_bytes() == b"zblorb"
    assert "-release" in calls[0]
    assert calls[1][-1] == str(project / "Build" / "output.z8")
    assert calls[2] == [str(inblorb), str(project / "Release.blurb"), str(output)]


def test_inform_callers_publish_zblorb_not_intermediate_z8():
    root = Path(update_data.__file__).resolve().parents[1]
    maintenance = Path(update_data.__file__).read_text(encoding="utf-8")
    ifplayer = (root / "engine" / "ifplayer.py").read_text(encoding="utf-8")
    presentation = (root / "engine" / "traversal" / "presentation.py").read_text(encoding="utf-8")

    assert '(".zblorb" if kind == "inform7" else ".z8")' in maintenance
    assert 'artifact = compile_dir / f"{str(alias or \'story\')}.zblorb"' in ifplayer
    assert 'artifact = compile_dir / f"{story_key}.zblorb"' in presentation
