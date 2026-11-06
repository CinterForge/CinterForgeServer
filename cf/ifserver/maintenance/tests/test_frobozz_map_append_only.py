import copy
import json
from pathlib import Path

import pytest

from cinter.ifserver.engine import ifplayer as ifplayer_module
from cinter.ifserver.maintenance import spatial_scene


def _scene(alias: str, room_ids: list[str]) -> dict:
    return {
        "games": {alias: {}},
        "rooms": {
            f"{alias}:{room_id}": {
                "id": f"{alias}:{room_id}",
                "canonical_room_id": room_id,
                "game": alias,
                "localXYZ": [float(index * 10), float(index), float(index * 20)],
                "groups": [f"game:{alias}"],
                "asset_ref": f"generated-{room_id}",
            }
            for index, room_id in enumerate(room_ids)
        },
        "groups": {
            f"game:{alias}": {
                "id": f"game:{alias}",
                "game": alias,
                "name": alias,
                "offset": [0.0, 0.0, 0.0],
            }
        },
    }


@pytest.mark.parametrize(
    ("alias", "legacy_story"),
    [("zork1", "Zork I"), ("zork3", "Zork III")],
)
def test_legacy_frobozz_override_appends_new_rooms_without_touching_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, alias: str, legacy_story: str
) -> None:
    target = tmp_path / alias / "map.json"
    existing_room = {
        "id": "old-room",
        "game": alias,
        "story": legacy_story,
        "canonical_room_id": "old-room",
        "name": "Kevin renamed this",
        "localXYZ": [901.25, 77.5, -321.0],
        "groups": ["kevin-custom-group"],
        "asset_ref": "kevin/custom.glb",
        "future_editor_field": {"must": "survive"},
    }
    legacy = {
        "rooms": {f"{legacy_story}:old-room": copy.deepcopy(existing_room)},
        "groups": {
            "kevin-custom-group": {
                "id": "kevin-custom-group",
                "game": alias,
                "name": "Kevin Group",
                "offset": [13.0, 14.0, 15.0],
            }
        },
    }
    monkeypatch.setattr(spatial_scene, "_story_override_path", lambda requested: target)
    monkeypatch.setattr(spatial_scene, "_legacy_frobozz_override", lambda: copy.deepcopy(legacy))

    scene = _scene(alias, ["old-room", "new-room"])
    payload, written = spatial_scene.ensure_story_override(scene, alias)

    assert written == target
    disk = json.loads(target.read_text(encoding="utf-8"))
    # The migrated legacy record keeps all fields represented by the story-map
    # schema exactly as authored; generated defaults must not overwrite them.
    assert disk["rooms"]["old-room"]["localXYZ"] == existing_room["localXYZ"]
    assert disk["rooms"]["old-room"]["groups"] == existing_room["groups"]
    assert disk["rooms"]["old-room"]["asset_ref"] == existing_room["asset_ref"]
    assert disk["rooms"]["new-room"] == spatial_scene._story_override_from_scene(scene, alias)["rooms"]["new-room"]
    assert payload == disk


def test_runtime_frobozz_sync_is_append_only(tmp_path: Path) -> None:
    canonical_path = tmp_path / "canonical.json"
    editable_path = tmp_path / "editable.json"
    edited_room = {
        "id": "Zork I:old-room",
        "game": "zork1",
        "story": "Zork I",
        "canonical_room_id": "old-room",
        "localXYZ": [999, 888, 777],
        "groups": ["kevin-group"],
        "asset_ref": "kevin.glb",
        "custom": {"keep": True},
    }
    editable = {
        "layout": {"spatialRevision": "old", "kevinLayout": "keep"},
        "rooms": {"Zork I:old-room": copy.deepcopy(edited_room)},
        "groups": {"kevin-group": {"id": "kevin-group", "offset": [9, 8, 7], "custom": True}},
        "connectors": [{"id": "existing-edge", "custom": "keep"}],
    }
    canonical = {
        "layout": {"spatialRevision": "new"},
        "rooms": {
            "Zork I:old-room": {**copy.deepcopy(edited_room), "localXYZ": [1, 2, 3]},
            "Zork III:new-room": {
                "id": "Zork III:new-room",
                "game": "zork3",
                "story": "Zork III",
                "canonical_room_id": "new-room",
                "localXYZ": [10, 20, 30],
            },
        },
        "groups": {
            "kevin-group": {"id": "kevin-group", "offset": [0, 0, 0]},
            "zork3-below": {"id": "zork3-below", "offset": [1, 1, 1]},
        },
        "connectors": [
            {"id": "existing-edge", "action": "canonical must not replace"},
            {"id": "new-edge", "from": "Zork III:new-room", "to": "Zork I:old-room"},
        ],
    }
    canonical_path.write_text(json.dumps(canonical), encoding="utf-8")
    editable_path.write_text(json.dumps(editable), encoding="utf-8")

    before_existing_room = copy.deepcopy(editable["rooms"]["Zork I:old-room"])
    before_existing_group = copy.deepcopy(editable["groups"]["kevin-group"])
    before_existing_connector = copy.deepcopy(editable["connectors"][0])

    assert ifplayer_module._sync_frobozz_spatial_revision(canonical_path, editable_path) is True
    merged = json.loads(editable_path.read_text(encoding="utf-8"))

    assert merged["rooms"]["Zork I:old-room"] == before_existing_room
    assert merged["groups"]["kevin-group"] == before_existing_group
    assert merged["connectors"][0] == before_existing_connector
    assert merged["rooms"]["Zork III:new-room"] == canonical["rooms"]["Zork III:new-room"]
    assert merged["groups"]["zork3-below"] == canonical["groups"]["zork3-below"]
    assert merged["connectors"][1] == canonical["connectors"][1]
    assert merged["layout"]["kevinLayout"] == "keep"
    assert merged["layout"]["spatialRevision"] == "new"


def test_update_data_sync_appends_new_all_room_without_changing_authored_floor_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    map_path = tmp_path / "map.json"
    levels = [348.0, 320.0, 292.0, 264.0, 236.0, 208.0, 180.0]
    old_room = {
        "id": "Zork I:old-room",
        "game": "zork1",
        "story": "Zork I",
        "canonical_room_id": "old-room",
        "name": "Kevin Edited",
        "localXYZ": [88.0, 236.0, 104.0],
        "baseXYZ": [88.0, 236.0, 104.0],
        "floorIndex": 4,
        "floorY": 236.0,
        "checkerCell": [5, 6],
        "groups": ["kevin-custom-group"],
        "asset_ref": "kevin/custom.glb",
        "future": {"keep": True},
    }
    payload = {
        "coordinateSystem": {
            "sharedFloorLevels": levels,
            "sharedFloorCount": len(levels),
            "checkerCellSize": 16,
            "checkerCellCenterOriginXZ": [8, 8],
        },
        "rooms": {"Zork I:old-room": copy.deepcopy(old_room)},
        "groups": {"kevin-custom-group": {"id": "kevin-custom-group", "game": "zork1", "offset": [0, 0, 0]}},
        "connectors": [],
    }
    map_path.write_text(json.dumps(payload), encoding="utf-8")
    scene = {
        "rooms": {
            "zork1:old-room": {"game": "zork1", "canonical_room_id": "old-room", "name": "Generated Old", "localXYZ": [0, 0, 0]},
            "zork1:new-room": {"game": "zork1", "canonical_room_id": "new-room", "name": "Recovered Room", "localXYZ": [9, 1, 0]},
        },
        "connectors": [
            {"game": "zork1", "from": "zork1:old-room", "to": "zork1:new-room", "action": "east"}
        ],
    }
    monkeypatch.setattr(
        spatial_scene,
        "story_specs",
        lambda **kwargs: (SimpleNamespace(alias="zork1", include_in_frobozz=True),),
    )

    before = copy.deepcopy(old_room)
    written, added = spatial_scene.sync_frobozz_all_map(scene, map_path)
    merged = json.loads(written.read_text(encoding="utf-8"))

    assert added == ["Zork I:new-room"]
    assert merged["rooms"]["Zork I:old-room"] == before
    assert merged["coordinateSystem"]["sharedFloorLevels"] == levels
    assert merged["coordinateSystem"]["sharedFloorCount"] == 7
    assert merged["rooms"]["Zork I:new-room"]["floorY"] == 236.0
    assert merged["rooms"]["Zork I:new-room"]["groups"] == ["kevin-custom-group"]
    assert any(edge.get("to") == "Zork I:new-room" for edge in merged["connectors"])


def test_merge_authored_preserves_existing_records_as_opaque_editor_data() -> None:
    existing = {
        "schema": spatial_scene.SCHEMA,
        "generated_at": "old",
        "coordinate_system": {"axes": "old"},
        "source_graph_sha256": {"zork1": "old"},
        "games": {"zork1": {"title": "old"}},
        "rooms": {
            "zork1:old": {
                "id": "zork1:old",
                "game": "zork1",
                "canonical_room_id": "old",
                "localXYZ": [101, 202, 303],
                "groups": ["kevin-group"],
                "asset_ref": "kevin/custom.glb",
                "kevin_future_field": {"must": "survive"},
            }
        },
        "groups": {
            "kevin-group": {
                "id": "kevin-group",
                "offset": [11, 22, 33],
                "members": ["zork1:old"],
                "kevin_future_group_field": True,
            }
        },
        "connectors": [
            {"id": "zork1:edge:0", "from": "zork1:old", "to": "zork1:old", "kevin_edit": "keep"}
        ],
        "kevin_top_level": {"keep": True},
    }
    default = {
        "schema": spatial_scene.SCHEMA,
        "generated_at": "new",
        "coordinate_system": {"axes": "Babylon XYZ"},
        "source_graph_sha256": {"zork1": "new"},
        "games": {"zork1": {"title": "new"}},
        "rooms": {
            "zork1:old": {"id": "zork1:old", "localXYZ": [0, 0, 0], "groups": ["game:zork1"]},
            "zork1:new": {"id": "zork1:new", "localXYZ": [1, 2, 3], "groups": ["game:zork1"]},
        },
        "groups": {
            "kevin-group": {"id": "kevin-group", "offset": [0, 0, 0]},
            "game:zork1": {"id": "game:zork1", "offset": [0, 0, 0]},
        },
        "connectors": [
            {"id": "zork1:edge:0", "from": "zork1:old", "to": "zork1:new"},
            {"id": "zork1:edge:1", "from": "zork1:new", "to": "zork1:old"},
        ],
    }

    before_room = copy.deepcopy(existing["rooms"]["zork1:old"])
    before_group = copy.deepcopy(existing["groups"]["kevin-group"])
    before_connector = copy.deepcopy(existing["connectors"][0])
    merged = spatial_scene.merge_authored(default, existing)

    assert merged["rooms"]["zork1:old"] == before_room
    assert merged["groups"]["kevin-group"] == before_group
    assert merged["connectors"][0] == before_connector
    assert merged["rooms"]["zork1:new"] == default["rooms"]["zork1:new"]
    assert merged["groups"]["game:zork1"] == default["groups"]["game:zork1"]
    assert merged["connectors"][1] == default["connectors"][1]
    assert merged["kevin_top_level"] == {"keep": True}
    assert merged["source_graph_sha256"] == default["source_graph_sha256"]


def test_recovered_frobozz_kevin_groups_keep_memberships_and_offsets() -> None:
    map_path = Path(__file__).resolve().parents[3] / "Story" / "STORY-Frobozz" / "Data" / "map" / "map.json"
    payload = json.loads(map_path.read_text(encoding="utf-8"))
    rooms = payload["rooms"]
    groups = payload["groups"]

    expected_members = {
        "house": {"Zork I:object:187", "Zork I:object:27", "Zork I:object:33", "Zork I:object:75"},
        "maze-2": {
            "Zork I:object:104", "Zork I:object:134", "Zork I:object:141", "Zork I:object:143",
            "Zork I:object:147", "Zork I:object:152", "Zork I:object:153", "Zork I:object:158",
            "Zork I:object:161", "Zork I:object:170", "Zork I:object:19", "Zork I:object:193",
            "Zork I:object:218", "Zork I:object:34", "Zork I:object:42", "Zork I:object:50",
            "Zork I:object:51", "Zork I:object:54", "Zork I:object:81",
        },
        "oddlyangledrooms": {
            "Zork II:object:121", "Zork II:object:142", "Zork II:object:185", "Zork II:object:19",
            "Zork II:object:202", "Zork II:object:226", "Zork II:object:242", "Zork II:object:75",
            "Zork II:object:95",
        },
        "bank": {
            "Zork II:object:102", "Zork II:object:152", "Zork II:object:2", "Zork II:object:200",
            "Zork II:object:204", "Zork II:object:243", "Zork II:object:49", "Zork II:object:64",
            "Zork II:object:92",
        },
    }
    for group_id, expected in expected_members.items():
        actual = {room_id for room_id, row in rooms.items() if group_id in (row.get("groups") or [])}
        assert actual == expected

    assert groups["oddlyangledrooms"]["offset"] == [-48, 0, -512]
    assert groups["house"]["userDefined"] is True
    assert groups["maze-2"]["userDefined"] is True
    assert groups["bank"]["userDefined"] is True
