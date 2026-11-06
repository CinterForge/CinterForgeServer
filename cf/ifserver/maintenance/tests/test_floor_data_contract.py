import json
from pathlib import Path

from cinter.ifserver.maintenance import frobozz_map


def test_frobozz_floor_model_comes_from_authored_map_data(tmp_path: Path) -> None:
    authored = {
        "coordinateSystem": {"sharedFloorLevels": [90, 60, 30, 0]},
        "rooms": {
            "A:r1": {"story": "A", "canonical_room_id": "r1", "floorY": 90, "localXYZ": [0, 90, 0]},
            "A:r2": {"story": "A", "canonical_room_id": "r2", "floorY": 30, "localXYZ": [0, 30, 0]},
        },
    }
    (tmp_path / "map.json").write_text(json.dumps(authored), encoding="utf-8")
    centers = {("A", "r1"): [0, 10, 0], ("A", "r2"): [0, -10, 0], ("A", "new"): [0, -8, 0]}

    levels, assignments = frobozz_map._authored_floor_model(tmp_path, centers)

    assert levels == [90.0, 60.0, 30.0, 0.0]
    assert assignments[("A", "r1")] == 90.0
    assert assignments[("A", "r2")] == 30.0
    assert assignments[("A", "new")] == 30.0




def test_shipped_world_floor_counts_are_data_driven() -> None:
    root = Path(__file__).resolve().parents[3]
    frobozz = json.loads((root / "Story" / "STORY-Frobozz" / "Data" / "map" / "map.json").read_text(encoding="utf-8"))
    dracula = json.loads((root / "Story" / "STORY-Dracula" / "Data" / "map.json").read_text(encoding="utf-8"))
    frobozz_levels = sorted({float(row["localXYZ"][1]) for row in frobozz["rooms"].values()}, reverse=True)
    dracula_levels = sorted({float(row["localXYZ"][1]) for row in dracula["rooms"].values()}, reverse=True)
    assert frobozz["coordinateSystem"]["sharedFloorCount"] == len(frobozz_levels)
    assert [float(v) for v in frobozz["coordinateSystem"]["sharedFloorLevels"]] == frobozz_levels
    assert len(frobozz_levels) == 7
    assert len(dracula_levels) == 4
