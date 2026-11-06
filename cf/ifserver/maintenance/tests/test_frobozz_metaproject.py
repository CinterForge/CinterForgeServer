from pathlib import Path

from cinter.ifserver.data.metaproject import constituent_aliases, load_metaproject
from cinter.ifserver.data.project_catalog import editor_project_ids, generate_projects_manifest

ROOT = Path(__file__).resolve().parents[3]
FROBOZZ = ROOT / "Story" / "STORY-Frobozz"


def test_frobozz_has_additive_inform_source_and_declarative_worlds():
    source = FROBOZZ / "Source" / "frobozz.inform" / "Source" / "story.ni"
    text = source.read_text(encoding="utf-8")
    assert '"Frobozz" by CinterForge' in text
    assert "The Metaproject Staging Area is a room." in text
    payload = load_metaproject(FROBOZZ)
    assert payload["project_type"] == "Series"
    assert [row["story_id"] for row in payload["stories"]] == [
        "STORY-Colossal-Cave-Adventure",
        "STORY-Zork-I-The-Great-Underground-Empire",
        "STORY-Zork-II-The-Wizard-of-Frobozz",
        "STORY-Zork-III-The-Dungeon-Master",
    ]
    assert payload["source"] == "Source/frobozz.inform/Source/story.ni"
    assert constituent_aliases(FROBOZZ) == ("cca", "zork1", "zork2", "zork3")
    assert payload["composition"] == {"map": "Data/map/map.json", "mode": "layered-3d"}
    assert payload["play"]["enabled"] is False


def test_frobozz_is_source_backed_editor_project_but_zorks_are_not():
    ids = editor_project_ids(ifplayer_root=ROOT)
    assert "STORY-Frobozz" in ids
    assert "STORY-Zork-I-The-Great-Underground-Empire" not in ids
    assert "STORY-Zork-II-The-Wizard-of-Frobozz" not in ids
    assert "STORY-Zork-III-The-Dungeon-Master" not in ids
    payload = generate_projects_manifest(ifplayer_root=ROOT, mode="editor", publish=False)
    row = next(row for row in payload["projects"] if row["id"] == "STORY-Frobozz")
    assert row["title"] == "Frobozz"
    assert row["project_type"] == "Series"
    assert row["story_ids"] == [
        "STORY-Colossal-Cave-Adventure",
        "STORY-Zork-I-The-Great-Underground-Empire",
        "STORY-Zork-II-The-Wizard-of-Frobozz",
        "STORY-Zork-III-The-Dungeon-Master",
    ]
