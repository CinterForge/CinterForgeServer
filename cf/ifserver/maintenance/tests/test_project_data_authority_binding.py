from pathlib import Path


def test_exact_project_data_binding_is_not_rewritten(monkeypatch, tmp_path):
    from cinter.ifserver.data import world_data

    project = tmp_path / "Projects" / "STORY-Dracula"
    data = project / "Data"
    data.mkdir(parents=True)
    monkeypatch.setenv("CINTERFORGE_IF_WORLD_DATA_DIR", str(data))
    monkeypatch.setattr(world_data, "canonical_dir", lambda alias: data)

    # project_root() is only consulted to establish the stable STORY id.
    from cinter.ifserver.data import project_paths
    monkeypatch.setattr(project_paths, "project_root", lambda alias: project)

    assert world_data.editable_dir("dracula") == data


def test_exact_project_data_binding_exposes_map_and_shell(monkeypatch, tmp_path):
    from cinter.ifserver.data import world_data
    from cinter.ifserver.data import project_paths

    project = tmp_path / "Projects" / "STORY-Dracula"
    data = project / "Data"
    data.mkdir(parents=True)
    (data / "map.json").write_text('{"rooms":{"old":{"name":"Mountain Road","localXYZ":[1,2,3]}}}')
    (data / "map_shell.json").write_text('{"floor_names":{"0":"Second Floor"},"floor_spacing":2}')

    monkeypatch.setenv("CINTERFORGE_IF_WORLD_DATA_DIR", str(data))
    monkeypatch.setattr(project_paths, "project_root", lambda alias: project)

    root = world_data.editable_dir("dracula")
    assert root == data
    assert (root / "map.json").is_file()
    assert (root / "map_shell.json").is_file()
