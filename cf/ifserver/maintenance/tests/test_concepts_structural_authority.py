from cinter.ifserver.model import concepts


def test_authored_category_cannot_demote_compiler_proven_room(monkeypatch):
    monkeypatch.setattr(
        concepts,
        "_authored_object_record",
        lambda _node_id: {
            "category": "object",
            "name": "Authored display name",
            "tags": ["custom"],
        },
    )
    node = {
        "id": "object:107",
        "type": "object",
        "name": "Compiled room name",
        "semantic_role": "room",
        "classes": ["Room"],
    }

    concepts.annotate_node(node)

    assert node["semantic_role"] == "room"
    assert node["name"] == "Authored display name"
    assert "custom" in node["semantic_tags"]
