from pathlib import Path


def test_canonical_world_bridges_authored_spatial_state_by_unique_room_name() -> None:
    source = (
        Path(__file__).resolve().parents[3]
        / "Runtime" / "Engine" / "World" / "CIFWorld.js"
    ).read_text(encoding="utf-8")

    assert "const authoredRoomsByName = new Map();" in source
    assert "topologyNameCounts.get(nameKey) === 1" in source
    assert "candidates.length === 1" in source
    assert "authoredRoom = candidates[0];" in source
    assert "Array.isArray(authoredRoom.localXYZ)" in source
