from cinter.ifserver.data import world_data


def _graph(*nodes):
    return {
        "story_id": "STORY-Collaboration-Test",
        "title": "Collaboration Test",
        "nodes": list(nodes),
    }


def _room(node_id, name):
    return {
        "id": node_id,
        "type": "object",
        "semantic_role": "room",
        "name": name,
    }


def _object(node_id, name):
    return {
        "id": node_id,
        "type": "object",
        "semantic_role": "object",
        "name": name,
        "classes": ["K2_thing"],
    }


def _character(node_id, name):
    return {
        "id": node_id,
        "type": "object",
        "semantic_role": "character",
        "name": name,
        "classes": ["K8_person"],
    }


def test_removed_structural_records_are_parked_and_survivors_keep_authored_state(monkeypatch):
    authored = {
        "rooms": {
            "records": {
                "room-a": {"id": "room-a", "name": "A", "localXYZ": [10, 20, 30]},
                "room-b": {"id": "room-b", "name": "B", "localXYZ": [40, 50, 60]},
            }
        },
        "objects": {
            "records": {
                "chest": {
                    "id": "chest",
                    "name": "Chest",
                    "assets": [{"uci": "ASSET-CHEST", "kind": "3d", "primary": True}],
                    "asset_transform": {"position": [1, 2, 3]},
                }
            }
        },
        "characters": {
            "records": {
                "bob": {
                    "id": "bob",
                    "name": "Bob",
                    "assets": [{"uci": "ASSET-BOB", "kind": "character", "primary": True}],
                }
            }
        },
    }
    monkeypatch.setattr(world_data, "load_dataset", lambda alias, kind: authored.get(kind))

    normalized = world_data.normalize_with_authored(
        _graph(
            _room("room-a", "A"),
            _room("room-c", "C"),
            _character("bob", "Bob"),
            _character("alice", "Alice"),
            _object("table", "Table"),
        )
    )

    assert normalized["rooms"]["records"]["room-a"]["localXYZ"] == [10, 20, 30]
    assert "room-b" not in normalized["rooms"]["records"]
    assert normalized["rooms"]["unassigned"]["room-b"]["localXYZ"] == [40, 50, 60]
    assert "room-c" in normalized["rooms"]["records"]

    assert normalized["characters"]["records"]["bob"]["assets"][0]["uci"] == "ASSET-BOB"
    assert "alice" in normalized["characters"]["records"]

    assert "chest" not in normalized["objects"]["records"]
    assert normalized["objects"]["unassigned"]["chest"]["assets"][0]["uci"] == "ASSET-CHEST"
    assert normalized["objects"]["unassigned"]["chest"]["asset_transform"]["position"] == [1, 2, 3]
    assert "table" in normalized["objects"]["records"]


def test_returning_structural_record_restores_parked_authored_state(monkeypatch):
    authored = {
        "objects": {
            "records": {},
            "unassigned": {
                "chest": {
                    "id": "chest",
                    "name": "Chest",
                    "assets": [{"uci": "ASSET-CHEST", "kind": "3d", "primary": True}],
                    "asset_transform": {"position": [4, 5, 6]},
                },
                "old-lamp": {"id": "old-lamp", "name": "Old Lamp"},
            },
        }
    }
    monkeypatch.setattr(world_data, "load_dataset", lambda alias, kind: authored.get(kind))

    normalized = world_data.normalize_with_authored(_graph(_object("chest", "Chest")))

    chest = normalized["objects"]["records"]["chest"]
    assert chest["assets"][0]["uci"] == "ASSET-CHEST"
    assert chest["asset_transform"]["position"] == [4, 5, 6]
    assert "chest" not in normalized["objects"]["unassigned"]
    assert "old-lamp" in normalized["objects"]["unassigned"]
