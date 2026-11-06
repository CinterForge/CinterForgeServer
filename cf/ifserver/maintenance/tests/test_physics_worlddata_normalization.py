from Server.data import world_data


def test_authored_physics_settings_do_not_require_records(monkeypatch):
    graph = {"story_id": "STORY-Test", "title": "Test", "nodes": [], "edges": [], "analysis": {}}
    authored_physics = {
        "schema": world_data.WORLD_DATA_SCHEMA,
        "story_id": "STORY-Test",
        "story_alias": "story-test",
        "kind": "physics",
        "settings": {"walkSpeed": 8.0},
    }
    monkeypatch.setattr(world_data, "load_dataset", lambda alias, kind: authored_physics if kind == "physics" else None)
    normalized = world_data.normalize_with_authored(graph, write_canonical=False)
    assert normalized["physics"]["settings"]["walkSpeed"] == 8.0
    assert "records" not in normalized["physics"]
