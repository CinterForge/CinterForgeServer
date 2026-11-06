from pathlib import Path

from cinter.ifserver.engine.source_topology import (
    _inform7_authored_topology,
    _inform7_cinterforge_export_topology,
)


def test_authored_inform7_topology_includes_horizontal_vertical_and_door_relations(tmp_path: Path):
    source = tmp_path / "Story.ni"
    source.write_text(
        "The Hall is a room.\n"
        "The Kitchen is east of the Hall.\n"
        "The Landing is up from the Kitchen.\n"
        "The Garden is a room.\n"
        "The Garden Door is a lockable door. It is east of the Landing and west of the Garden.\n",
        encoding="utf-8",
    )
    nodes = [
        {"id": "hall", "name": "Hall", "type": "room"},
        {"id": "kitchen", "name": "Kitchen", "type": "room"},
        {"id": "landing", "name": "Landing", "type": "room"},
        {"id": "garden", "name": "Garden", "type": "room"},
    ]
    report = _inform7_authored_topology(tmp_path, {row["id"] for row in nodes}, nodes)
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}
    assert report["available"] is True
    assert ("hall", "kitchen", "east") in triples
    assert ("kitchen", "hall", "west") in triples
    assert ("kitchen", "landing", "up") in triples
    assert ("landing", "kitchen", "down") in triples
    assert ("landing", "garden", "east") in triples
    assert ("garden", "landing", "west") in triples



def test_authored_inform7_topology_includes_predeclared_portal_relation(tmp_path: Path):
    source = tmp_path / "story.ni"
    source.write_text(
        "The Gatehouse Exterior is a room.\n"
        "The Outer Courtyard is a room.\n"
        "The Outer Gate is a door.\n"
        "The Outer Gate is east of the Gatehouse Exterior and west of the Outer Courtyard.\n",
        encoding="utf-8",
    )
    nodes = [
        {"id": "gatehouse", "name": "Gatehouse Exterior", "type": "room"},
        {"id": "courtyard", "name": "Outer Courtyard", "type": "room"},
    ]
    report = _inform7_authored_topology(tmp_path, {row["id"] for row in nodes}, nodes)
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}
    assert ("gatehouse", "courtyard", "east") in triples
    assert ("courtyard", "gatehouse", "west") in triples

def test_source_runtime_match_accepts_authoritative_zblorb_in_source_tree(tmp_path: Path):
    import hashlib
    from cinter.ifserver.engine.source_topology import _source_matches_runtime

    runtime = tmp_path / "Castle Dracula.zblorb"
    runtime.write_bytes(b"FORM-zblorb-runtime")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()

    matched, relative = _source_matches_runtime(tmp_path, digest)
    assert matched is True
    assert relative == "Castle Dracula.zblorb"


def test_source_runtime_match_keeps_native_z8_support(tmp_path: Path):
    import hashlib
    from cinter.ifserver.engine.source_topology import _source_matches_runtime

    runtime = tmp_path / "HugeCave.z8"
    runtime.write_bytes(b"native-z8-runtime")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()

    matched, relative = _source_matches_runtime(tmp_path, digest)
    assert matched is True
    assert relative == "HugeCave.z8"


def test_matching_source_root_accepts_sibling_compiled_zblorb(tmp_path: Path):
    import hashlib
    from cinter.ifserver.engine.source_topology import _matching_source_root

    builds = tmp_path / "Builds" / "InteractiveFiction"
    source = builds / "Sources" / "STORY-Dracula"
    source.mkdir(parents=True)
    compiled = builds / "Compiled" / "STORY-Dracula"
    compiled.mkdir(parents=True)
    runtime = compiled / "Dracula.zblorb"
    runtime.write_bytes(b"FORM-authoritative-dracula")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()

    payload = builds / "Intermediates" / "ProductStaging" / "Interactive Fiction Starter Pack"
    payload.mkdir(parents=True)
    assert _matching_source_root(payload, "STORY-Dracula", digest) == source


def test_authored_inform7_topology_handles_multiple_sentences_on_one_line(tmp_path: Path):
    source = tmp_path / "story.ni"
    source.write_text(
        "The Hall is a room. The Kitchen is east of the Hall. "
        "The Landing is up from the Kitchen.\n",
        encoding="utf-8",
    )
    nodes = [
        {"id": "hall", "name": "Hall", "type": "room"},
        {"id": "kitchen", "name": "Kitchen", "type": "room"},
        {"id": "landing", "name": "Landing", "type": "room"},
    ]
    report = _inform7_authored_topology(tmp_path, {row["id"] for row in nodes}, nodes)
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}
    assert ("hall", "kitchen", "east") in triples
    assert ("kitchen", "hall", "west") in triples
    assert ("kitchen", "landing", "up") in triples
    assert ("landing", "kitchen", "down") in triples



def test_cinterforge_export_topology_uses_explicit_room_and_edge_records(tmp_path: Path):
    source = tmp_path / "story.ni"
    source.write_text(
        'say "ROOM|mountain_road|Mountain Road|-45|0|-5|canonical[line break]";\n'
        'say "ROOM|gatehouse_exterior|Gatehouse Exterior|-30|0|0|canonical[line break]";\n'
        'say "ROOM|outer_courtyard|Outer Courtyard|-15|0|0|canonical[line break]";\n'
        'say "EDGE|mountain_road|east|gatehouse_exterior[line break]";\n'
        'say "EDGE|gatehouse_exterior|east|outer_courtyard|outer_gate[line break]";\n',
        encoding="utf-8",
    )
    nodes = [
        {"id": "road", "name": "Mountain Road", "type": "room"},
        {"id": "gatehouse", "name": "Gatehouse Exterior", "type": "room"},
        {"id": "courtyard", "name": "Outer Courtyard", "type": "room"},
    ]
    report = _inform7_cinterforge_export_topology(tmp_path, {row["id"] for row in nodes}, nodes)
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}
    assert ("road", "gatehouse", "east") in triples
    assert ("gatehouse", "road", "west") in triples
    assert ("gatehouse", "courtyard", "east") in triples
    assert ("courtyard", "gatehouse", "west") in triples
    portal_edges = [row for row in report["edges"] if row.get("via_portal") == "outer_gate"]
    assert len(portal_edges) == 2


def test_inform7_topology_ignores_stale_generated_and_extracted_source_copies(tmp_path: Path):
    from cinter.ifserver.engine.source_topology import _authoritative_inform7_source_files

    project = tmp_path / "Builds" / "InteractiveFiction" / "Projects" / "STORY-Example"
    maintained = project / "Source" / "example.inform" / "Source" / "story.ni"
    maintained.parent.mkdir(parents=True)
    maintained.write_text("The Hall is a room. The Kitchen is east of the Hall.\n", encoding="utf-8")

    generated = project / "Source" / "CinterForgeSource.inform" / "Source" / "story.ni"
    generated.parent.mkdir(parents=True)
    generated.write_text("The Wrong Room is a room.\n", encoding="utf-8")

    extracted = project / "Source" / "Extracted" / "old.inform" / "Source" / "story.ni"
    extracted.parent.mkdir(parents=True)
    extracted.write_text("The Stale Room is a room.\n", encoding="utf-8")

    files = _authoritative_inform7_source_files(project / "Source")
    assert files == [maintained.resolve()]


def test_generated_inform7_topology_maps_runtime_compiler_symbols_without_gameinfo_dbg(tmp_path: Path):
    from cinter.ifserver.engine.source_topology import _inform7_generated_topology

    inform_project = tmp_path / "example.inform"
    source_dir = inform_project / "Source"
    build_dir = inform_project / "Build"
    source_dir.mkdir(parents=True)
    build_dir.mkdir(parents=True)
    (source_dir / "story.ni").write_text(
        "The Hall is a room. The Kitchen is east of the Hall.\n",
        encoding="utf-8",
    )
    (build_dir / "auto.inf").write_text(
        "Constant No_Directions = 2;\n"
        "K3_direction I_east_U1 with IK3_Count 0 with name 'east'\n;\n"
        "K3_direction I_west_U1 with IK3_Count 1 with name 'west'\n;\n"
        "K1_room I_hall_U1 with IK1_Count 0\n;\n"
        "K1_room I_kitchen_U1 with IK1_Count 1\n;\n"
        "Array Map_Storage --> [ I_kitchen_U1; 0; 0; I_hall_U1; ];\n",
        encoding="utf-8",
    )

    nodes = [
        {"id": "object:38", "name": "(I_hall_U1)", "semantic_role": "room"},
        {"id": "object:40", "name": "(I_kitchen_U1)", "semantic_role": "room"},
    ]
    report = _inform7_generated_topology(
        tmp_path,
        {"object:38", "object:40"},
        nodes,
    )
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}
    assert report["available"] is True
    assert report["mapped_source_room_count"] == 2
    assert report["gameinfo_dbg_relative_path"] == ""
    assert ("object:38", "object:40", "east") in triples
    assert ("object:40", "object:38", "west") in triples


def test_inform7_room_symbol_mapping_uses_runtime_identity_before_semantic_room_labels(tmp_path: Path):
    """Compiler K1_room identity must define rooms before heuristic semantics do."""
    from cinter.ifserver.engine.source_topology import _inform7_room_symbol_object_ids

    inform_project = tmp_path / "example.inform"
    source_dir = inform_project / "Source"
    build_dir = inform_project / "Build"
    source_dir.mkdir(parents=True)
    build_dir.mkdir(parents=True)
    (source_dir / "story.ni").write_text(
        "The Hall is a room. The Kitchen is east of the Hall.\n",
        encoding="utf-8",
    )
    (build_dir / "auto.inf").write_text(
        "K1_room I_hall_U1 with IK1_Count 0\n;\n"
        "K1_room I_kitchen_U1 with IK1_Count 1\n;\n",
        encoding="utf-8",
    )

    # Deliberately give the exact compiler rooms no semantic room label and give
    # an unrelated object one. Source promotion must follow compiler identity,
    # not the preexisting heuristic classification.
    nodes = [
        {"id": "object:38", "name": "(I_hall_U1)", "semantic_role": "object"},
        {"id": "object:40", "name": "(I_kitchen_U1)", "semantic_role": "object"},
        {"id": "object:41", "name": "Unrelated", "semantic_role": "room"},
    ]
    mapping = _inform7_room_symbol_object_ids(tmp_path, nodes)
    assert mapping == {
        "I_hall_U1": "object:38",
        "I_kitchen_U1": "object:40",
    }


def test_inform7_room_symbol_mapping_preserves_possessive_apostrophe_identity(tmp_path: Path):
    """Inform's _s_ compiler spelling and runtime apostrophe spelling are identical identity."""
    from cinter.ifserver.engine.source_topology import _inform7_room_symbol_object_ids

    source_root = tmp_path / "Source"
    build_root = source_root / "story.inform" / "Build"
    build_root.mkdir(parents=True)
    (build_root / "auto.inf").write_text(
        "K1_room I_three_women_s_room_U1    with short_name bc_U1\n;\n"
        "K1_room I_count_s_corridor_U1    with short_name bc_U2\n;\n"
        "K1_room I_count_s_chamber_U1    with short_name bc_U3\n;\n",
        encoding="utf-8",
    )
    graph_nodes = [
        {"id": "object:67", "name": "(I_three_women's_room_U1)"},
        {"id": "object:69", "name": "(I_count’s_corridor_U1)"},
        {"id": "object:72", "name": "(I_count_s_chamber_U1)"},
    ]

    mapping = _inform7_room_symbol_object_ids(source_root, graph_nodes)

    assert mapping == {
        "I_three_women_s_room_U1": "object:67",
        "I_count_s_corridor_U1": "object:69",
        "I_count_s_chamber_U1": "object:72",
    }


def test_generated_inform7_topology_uses_k1_room_catalog_and_apostrophe_identity(tmp_path: Path):
    """Generic Inform imports must not need EXPORTDATA or heuristic room labels."""
    from cinter.ifserver.engine.source_topology import _inform7_generated_topology

    inform_project = tmp_path / "example.inform"
    source_dir = inform_project / "Source"
    build_dir = inform_project / "Build"
    source_dir.mkdir(parents=True)
    build_dir.mkdir(parents=True)
    (source_dir / "story.ni").write_text(
        "The Count's Corridor is a room. The Count's Chamber is west of the Count's Corridor.\n",
        encoding="utf-8",
    )
    (build_dir / "auto.inf").write_text(
        "Constant No_Directions = 2;\n"
        "K3_direction I_east_U1 with IK3_Count 0 with name 'east'\n;\n"
        "K3_direction I_west_U1 with IK3_Count 1 with name 'west'\n;\n"
        "K1_room I_count_s_corridor_U1 with IK1_Count 0\n;\n"
        "K1_room I_count_s_chamber_U1 with IK1_Count 1\n;\n"
        "Array Map_Storage --> [ 0; I_count_s_chamber_U1; I_count_s_corridor_U1; 0; ];\n",
        encoding="utf-8",
    )

    # Neither object has been heuristically classified as a room.  The compiler
    # K1_room catalog plus exact compiler-symbol identity must still recover both.
    nodes = [
        {"id": "object:69", "name": "(I_count’s_corridor_U1)", "semantic_role": "object"},
        {"id": "object:72", "name": "(I_count's_chamber_U1)", "semantic_role": "object"},
    ]
    report = _inform7_generated_topology(tmp_path, set(), nodes)
    triples = {(row["from"], row["to"], row["action"]) for row in report["edges"]}

    assert report["available"] is True
    assert report["source_room_count"] == 2
    assert report["mapped_source_room_count"] == 2
    assert ("object:69", "object:72", "west") in triples
    assert ("object:72", "object:69", "east") in triples


def test_exact_inform7_room_identity_discards_incompatible_heuristic_room_name(tmp_path: Path, monkeypatch):
    """Exact K1_room identity must not inherit an object's stale observed label."""
    from cinter.ifserver.engine import source_topology

    source_root = tmp_path / "example.inform"
    build_dir = source_root / "Build"
    build_dir.mkdir(parents=True)
    (source_root / "Source").mkdir(parents=True)
    (source_root / "Source" / "story.ni").write_text("The West Gallery is a room.\n", encoding="utf-8")
    (build_dir / "auto.inf").write_text(
        "K1_room I_west_gallery_U1 with IK1_Count 0\n;\n", encoding="utf-8"
    )

    graph = {
        "story_id": "STORY-Test",
        "nodes": [
            {
                "id": "object:38",
                "type": "object",
                "name": "(I_west_gallery_U1)",
                "semantic_role": "room",
                "structurally_inferred_room": True,
                "matched_room_name": "Guest Wing Door",
            }
        ],
    }

    monkeypatch.setattr(source_topology, "_matching_source_root", lambda *_args, **_kwargs: source_root)
    monkeypatch.setattr(source_topology, "_source_matches_runtime", lambda *_args, **_kwargs: (True, "runtime.z8"))

    result = source_topology.promote_matching_source_rooms(
        graph, tmp_path / "Graphs" / "STORY-Test", runtime_sha256="abc"
    )

    assert result["source_format"] == "inform7-generated-map"
    room = graph["nodes"][0]
    assert room["semantic_role"] == "room"
    assert room["matched_room_name"] == "west gallery"
    assert room["discarded_heuristic_room_name"] == "Guest Wing Door"


def test_inform7_symbol_name_compatibility_preserves_real_room_name():
    from cinter.ifserver.engine.source_topology import _inform7_symbol_matches_printed_name

    assert _inform7_symbol_matches_printed_name("I_three_women_s_room_U1", "Three Women's Room")
    assert _inform7_symbol_matches_printed_name("I_count_s_corridor_U1", "Count’s Corridor")
    assert not _inform7_symbol_matches_printed_name("I_west_gallery_U1", "Guest Wing Door")
    assert not _inform7_symbol_matches_printed_name("I_count_s_chamber_U1", "Brass Gate Key")


def test_exact_inform7_room_identity_survives_later_runtime_correlation():
    """Traversal evidence cannot rename a compiler-proven Inform room."""
    from cinter.ifserver.engine import zmachine

    graph = {
        "nodes": [
            {
                "id": "object:38",
                "type": "object",
                "name": "West Gallery",
                "semantic_role": "room",
                "source_room_symbol": "I_west_gallery_U1",
                "source_room_name": "West Gallery",
                "matched_room_name": "West Gallery",
                "object_number": 38,
            },
        ],
        "edges": [],
    }

    # Force the runtime correlation stage to claim the exact compiler room was
    # observed under a different visible label. The authoritative source name
    # must survive unchanged.
    original = zmachine._static_room_matches_from_traversal
    try:
        zmachine._static_room_matches_from_traversal = lambda _graph: {
            "Guest Wing Door": graph["nodes"][0]
        }
        zmachine.enrich_zstructure_from_traversal(graph)
    finally:
        zmachine._static_room_matches_from_traversal = original

    room = graph["nodes"][0]
    assert room["matched_room_name"] == "West Gallery"
    assert room["source_room_name"] == "West Gallery"
