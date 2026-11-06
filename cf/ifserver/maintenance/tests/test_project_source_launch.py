from pathlib import Path

from cf.ifserver.data.project_source import find_source_runtime, resolve_project_source


def _write(path: Path, text: str = "source") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_resolves_source_folder_layouts_without_story_specific_rules(tmp_path: Path):
    devours = tmp_path / "STORY-All-Things-Devours"
    _write(devours / "Source/Downloads/devours.inf")
    assert resolve_project_source(devours).source.name == "devours.inf"

    library = tmp_path / "STORY-The-Library-of-Horror"
    _write(library / "Source/Extracted/PunyInform-6_8/tests/test1.inf")
    _write(library / "Source/Extracted/PunyInform-6_8/howto/demo.inf")
    main = _write(library / "Source/Extracted/PunyInform-6_8/library_of_horror.inf")
    assert resolve_project_source(library).source == main

    zork = tmp_path / "STORY-Zork-III-The-Dungeon-Master"
    _write(zork / "Source/Repository/zork3/dungeon.zil")
    main = _write(zork / "Source/Repository/zork3/zork3.zil")
    runtime = zork / "Source/Repository/zork3/COMPILED/zork3.z3"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"runtime")
    assert resolve_project_source(zork).source == main
    assert find_source_runtime(zork) == runtime


def test_prefers_maintained_inform_project_over_extracted_and_local_copies(tmp_path: Path):
    project = tmp_path / "STORY-Dracula"
    maintained = _write(project / "Source/dracula.inform/Source/story.ni")
    _write(project / "Source/Extracted/CinterForgeSource.inform/Source/story.ni")
    _write(project / "Source/Local/dracula.inform/Source/story.ni")
    assert resolve_project_source(project).source == maintained


def test_source_only_project_is_editor_launch_candidate(tmp_path: Path):
    from cf.ifserver.data import project_catalog

    root = tmp_path / "ifplayer"
    project = root / "Story/STORY-Source-Only"
    _write(project / "Source/Downloads/source_only.inf")
    payload = project_catalog.generate_projects_manifest(ifplayer_root=root, mode="editor", publish=False)
    assert [row["id"] for row in payload["projects"]] == ["STORY-Source-Only"]
    assert project_catalog.editor_project_ids(ifplayer_root=root) == {"STORY-Source-Only"}


def test_ignores_legacy_generated_cinterforge_inform_wrapper(tmp_path: Path):
    project = tmp_path / "STORY-Generic"
    maintained = _write(project / "Source/game.inform/Source/story.ni", '"Game" by Tester')
    _write(project / "Source/CinterForgeSource.inform/Source/story.ni", '"Generated copy" by Compiler')

    resolved = resolve_project_source(project)

    assert resolved.source == maintained


def test_zil_project_uses_existing_runtime_without_compiling(tmp_path: Path, monkeypatch):
    from cf.ifserver.data.project_source import build_project_source_runtime
    from cf.ifserver.maintenance import update_data

    project = tmp_path / "STORY-Zork-I-The-Great-Underground-Empire"
    _write(project / "Source/Repository/zork1/zork1.zil", '<ROOM WEST-HOUSE>')
    runtime = project / "Source/Repository/zork1/COMPILED/zork1.z3"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"existing-zmachine-runtime")

    def forbidden_compile(*args, **kwargs):
        raise AssertionError("ZILF must never be invoked for a ZIL Project Build")

    monkeypatch.setattr(update_data, "compile_zil", forbidden_compile)
    prepared = build_project_source_runtime(project, tmp_path / "launch")

    assert prepared.name == "zork1.z3"
    assert prepared.read_bytes() == runtime.read_bytes()


def test_zil_project_requires_existing_compiled_runtime(tmp_path: Path):
    from cf.ifserver.data.project_source import build_project_source_runtime

    project = tmp_path / "STORY-ZIL-Without-Runtime"
    _write(project / "Source/game/game.zil", '<ROOM START>')

    try:
        build_project_source_runtime(project, tmp_path / "launch")
    except RuntimeError as exc:
        assert "existing compiled Z-machine story" in str(exc)
        assert "does not compile ZIL" in str(exc)
    else:
        raise AssertionError("ZIL Project without a compiled runtime must fail loudly")


def test_project_root_uses_workspace_builds_even_with_native_storage(tmp_path: Path, monkeypatch):
    from cf.ifserver.data import project_paths
    from cf.io import CinterIO

    builds = tmp_path / "Builds"
    monkeypatch.setenv("CINTERFORGE_INSTALL_STORAGE_ROOT", str(tmp_path / "native"))
    monkeypatch.setenv("CINTERFORGE_STORAGE_ROOT", str(tmp_path / "secondary"))
    monkeypatch.setattr(CinterIO, "cinterforgeBuildsRootPath", lambda repo_root=None: builds)

    assert project_paths.story_root() == builds / "InteractiveFiction" / "Projects"


def test_legacy_installed_projects_copy_only_missing_and_preserve_original(tmp_path: Path):
    from cf.ifserver.data.project_paths import copy_installed_projects_into_builds
    source = tmp_path / "Steam/InteractiveFiction/Projects"
    destination = tmp_path / "Builds/InteractiveFiction/Projects"
    initial = _write(source / "STORY-Example/Source/story.ni", '"Example" by Test')
    moved = copy_installed_projects_into_builds(source, destination)
    copied = destination / "STORY-Example/Source/story.ni"
    assert moved == [(initial, copied)]
    assert initial.exists() and copied.read_bytes() == initial.read_bytes()
    assert copy_installed_projects_into_builds(source, destination) == []
    copied.write_text("conflicting edit", encoding="utf-8")
    try:
        copy_installed_projects_into_builds(source, destination)
    except RuntimeError as exc:
        assert "refusing overwrite" in str(exc)
    else:
        raise AssertionError("A conflicting Project must not be overwritten")


def test_launch_prefers_built_project_story_before_source_compilation():
    """Play/Test must not require a source compiler when a built Story exists."""
    engine = Path(__file__).resolve().parents[2] / "engine" / "ifplayer.py"
    body = engine.read_text(encoding="utf-8")

    built_story_guard = "if story_payload.is_dir():"
    source_compile_guard = "if source_payload.is_dir():"
    compile_call = "build_project_source_runtime(checked_in_project, launch_build_root)"

    assert built_story_guard in body
    assert source_compile_guard in body
    assert compile_call in body
    assert body.index(built_story_guard) < body.index(source_compile_guard)
    assert body.index(source_compile_guard) < body.index(compile_call)
    assert "Using built Project Story runtime+graph" in body
