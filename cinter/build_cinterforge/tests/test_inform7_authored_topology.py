from pathlib import Path

from cinter.ifplayer.Server.engine.source_topology import _inform7_authored_topology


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
    from cinter.ifplayer.Server.engine.source_topology import _source_matches_runtime

    runtime = tmp_path / "Castle Dracula.zblorb"
    runtime.write_bytes(b"FORM-zblorb-runtime")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()

    matched, relative = _source_matches_runtime(tmp_path, digest)
    assert matched is True
    assert relative == "Castle Dracula.zblorb"


def test_source_runtime_match_keeps_native_z8_support(tmp_path: Path):
    import hashlib
    from cinter.ifplayer.Server.engine.source_topology import _source_matches_runtime

    runtime = tmp_path / "HugeCave.z8"
    runtime.write_bytes(b"native-z8-runtime")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()

    matched, relative = _source_matches_runtime(tmp_path, digest)
    assert matched is True
    assert relative == "HugeCave.z8"


def test_matching_source_root_accepts_sibling_compiled_zblorb(tmp_path: Path):
    import hashlib
    from cinter.ifplayer.Server.engine.source_topology import _matching_source_root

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
