"""Resolve Project Source and verified source-backed Build evidence.

The editable .ni source and JSON overlays are independent authorities. Legacy
runtime discovery/build helpers remain separate from Inform 7 candidates.
"""
from __future__ import annotations
from ServerSDK.Common.InteractiveFiction.StoryEntities import authored_member, organized_source
from cf.ifserver.data.project_paths import authored_root

import hashlib
import json
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

SOURCE_SUFFIXES = {".inf", ".ni", ".i7", ".zil"}
GENERATED_SOURCE_COMPONENTS = {"cinterforgesource.inform", "intermediates"}


def _is_generated_source_copy(path: Path, source_root: Path) -> bool:
    """Return True for compiler wrappers that must never become Project Source authority."""
    relative_parts = {part.casefold() for part in path.relative_to(source_root).parts}
    return bool(relative_parts & GENERATED_SOURCE_COMPONENTS)
RUNTIME_SUFFIXES = {f".z{i}" for i in range(1, 9)} | {".zblorb"}


@dataclass(frozen=True)
class ProjectSource:
    kind: str
    source: Path
    source_root: Path


def _words(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", value.casefold())
        if token not in {"story", "the", "of", "a", "an", "and"}
    }


def _source_score(path: Path, source_root: Path, story_id: str) -> tuple[int, int, str]:
    relative = path.relative_to(source_root)
    parts = [part.casefold() for part in relative.parts]
    stem_words = _words(path.stem)
    story_words = _words(story_id.removeprefix("STORY-"))
    score = 0
    score += 20 * len(stem_words & story_words)
    if path.name.casefold() == "story.ni":
        score += 25
    if path.suffix.casefold() == ".zil" and path.parent.name.casefold() in path.stem.casefold():
        score += 50
    if any(part in {"tests", "test", "howto", "documentation", "examples", "example"} for part in parts):
        score -= 100
    if any(part in {"local", "extracted"} for part in parts[:-1]):
        score -= 10
    # Prefer the authored project/source nearest the Project Source root when
    # semantic identity is otherwise equal. This keeps generated/compiler copies
    # from silently outranking the maintained source.
    return score, -len(relative.parts), relative.as_posix().casefold()


def authoritative_ni_source(project: Path) -> Path | None:
    """Find the authored Inform 7 entry, excluding generated and example sources.

    A real .ni entry takes precedence over compiled artifacts and historical
    source hints. An ambiguous entry is an error, not a reason to use Z-code.
    """
    project = Path(project).resolve()
    source_root = project / "Source"
    if not source_root.is_dir():
        return None
    ignored = {"build", "index", "release", "examples", "example", "tests", "test", "documentation", "__macosx"}
    search_root = source_root / 'Code' if organized_source(source_root) else source_root
    candidates = [p for p in search_root.rglob("*")
                  if p.is_file() and p.suffix.casefold() == ".ni"
                  and not p.name.startswith("._")
                  and not _is_generated_source_copy(p, source_root)
                  and not any(part.casefold() in ignored for part in p.relative_to(source_root).parts[:-1])]
    if not candidates:
        return None
    ranked = sorted(((_source_score(p, source_root, project.name), p) for p in candidates), reverse=True)
    score, source = ranked[0]
    tied = [p for rank, p in ranked if rank[:2] == score[:2]]
    if len(tied) > 1:
        raise RuntimeError(f"Ambiguous Inform 7 .ni entry in {project}: {tied}")
    return source


def inspect_inform7_project(project: Path) -> dict:
    """Return provisional authored semantics, without reading Story or Play.

    JSON overlays remain authored independent inputs. The outline does not
    synthesize, replace or mutate those inputs or certify compiler semantics.
    """
    source = authoritative_ni_source(project)
    if source is None:
        raise RuntimeError(f"No authoritative Inform 7 .ni in {project}")
    if not source.resolve().is_relative_to(Path(project).resolve() / "Source"):
        raise PermissionError("Inform source escapes project")
    from cf.ifserver.engine.source_topology import inform7_source_outline

    outline = inform7_source_outline(source.read_bytes().decode("utf-8"))
    outline["source_entry"] = source.relative_to(Path(project).resolve() / "Source").as_posix()
    manifest = Path(project).resolve() / 'Project/metaproject.json'
    if manifest.is_file():
        if not manifest.resolve().is_relative_to(Path(project).resolve()):
            raise PermissionError('Project manifest escapes project')
        from cf.ifserver.data.metaproject import load_metaproject
        series = load_metaproject(Path(project))
        # Membership is manifest authority, not a story-name special case.
        # Do not promote physical map nodes to logical source entities.
        outline['composition'] = {
            'members': series['stories'],
            'map': series.get('composition', {}).get('map'),
            'standalone_play': series.get('play', {}).get('enabled'),
            'semantic_scope': 'local-source-only; constituent outputs required',
        }
    return outline


def inform7_authored_input_sha256(project: Path) -> str:
    """Fingerprint the authored entry and local extensions, not compiled output."""
    project = Path(project).resolve()
    source = authoritative_ni_source(project)
    if source is None:
        raise RuntimeError('No authoritative Inform 7 source')
    root = project / 'Source'
    search_root = root / 'Code' if organized_source(root) else root
    extensions = [p for p in search_root.rglob('*.i7x') if p.is_file()
                  and not p.name.startswith('._')
                  and not any(part.casefold() in {'build','index','release','__macosx'}
                              for part in p.relative_to(root).parts[:-1])
                  and not _is_generated_source_copy(p, root)]
    digest = hashlib.sha256()
    for p in sorted({source, *extensions}):
        if not p.resolve().is_relative_to(root):
            raise PermissionError('Inform input escapes authored Source')
        name = p.relative_to(root).as_posix().encode('utf-8')
        digest.update(len(name).to_bytes(8, 'big'))
        digest.update(name)
        digest.update(hashlib.sha256(p.read_bytes()).digest())
    return digest.hexdigest()


def read_inform7_candidate_receipt(folder: Path) -> dict:
    """Read the content-addressed receipt, rejecting a substituted directory."""
    folder = Path(folder)
    receipt_path = folder / 'candidate.json'
    if (folder.is_symlink() or not folder.is_dir()
            or receipt_path.is_symlink() or not receipt_path.is_file()):
        raise RuntimeError(f'Missing or invalid Build candidate receipt: {folder}')
    raw = receipt_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != folder.name:
        raise RuntimeError('Build candidate receipt integrity mismatch: ' + folder.name)
    receipt = json.loads(raw)
    if receipt.get('schema') != 'cinterforge.inform7.build-candidate.v1':
        raise RuntimeError(f'Unknown Build candidate schema: {folder}')
    return receipt


def read_inform7_candidate_member(folder: Path, receipt: dict, name: str) -> bytes:
    """Read exactly one declared regular payload and verify its digest."""
    if (not isinstance(name, str) or not name or '/' in name or '\\' in name
            or Path(name).name != name or name in {'.', '..'}
            or name not in receipt.get('files', {})):
        raise RuntimeError(f'Invalid Build candidate member: {name}')
    path = folder / name
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f'Build candidate {name} missing: {folder.name}')
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != receipt['files'][name]:
        label = 'semantic' if name == 'semantic.json' else name
        raise RuntimeError(f'Build candidate {label} integrity mismatch: {folder.name}')
    return blob


def verify_inform7_candidate_source(project: Path, receipt: dict) -> None:
    """Reject a receipt for a different project, source entry or input closure."""
    project = Path(project).resolve()
    source = authoritative_ni_source(project)
    if (source is None or receipt.get('story_id') != project.name
            or receipt.get('authored_input_sha256') != inform7_authored_input_sha256(project)
            or receipt.get('source_sha256') != hashlib.sha256(source.read_bytes()).hexdigest()
            or receipt.get('source_entry') != source.relative_to(project).as_posix()):
        raise RuntimeError(f'Stale or mismatched Inform 7 Build candidate: {project}')


def verified_source_candidate(project: Path, folder: Path) -> dict:
    """Require a fresh, intact compiler-backed Build before staging it.

    Native execution coverage is independent of Glulx reference play.
    """
    receipt = read_inform7_candidate_receipt(folder)
    verify_inform7_candidate_source(project, receipt)
    _verify_source_product_payload(folder, receipt)
    return receipt


def _verify_source_product_payload(folder: Path, receipt: dict) -> None:
    required = {"semantic.json", "native_game.json", "reconciliation.json", "reference.ulx",
                "website.html", "website.css"}
    if not required.issubset(receipt.get("files", {})):
        raise RuntimeError(f"Incomplete source-backed Story: {folder}")
    for name in receipt["files"]:
        read_inform7_candidate_member(folder, receipt, name)
    model = json.loads(read_inform7_candidate_member(folder, receipt, "native_game.json"))
    # Existing sealed v1 products remain readable. Newly built semantic views
    # form a complete projection of the same profile, never another authority.
    from cf.ifserver.engine.story_bindings import generated_semantics
    views = generated_semantics(model)
    if set(views) & set(receipt['files']):
        for name, expected in views.items():
            if json.loads(read_inform7_candidate_member(folder, receipt, name)) != expected:
                raise RuntimeError(f'Inconsistent generated semantic view: {name}')
    evidence = receipt.get("compiler_world", {})
    if (model.get("source_sha256") != receipt.get("source_sha256")
            or not evidence.get("fresh_translation")
            or type(evidence.get("identity_resolved")) is not bool):
        raise RuntimeError(f"Invalid compiler-backed semantic provenance: {folder}")
    # Native execution coverage is not reference Game/Site integrity.
    # Keep the diagnostic evidence intact; reject inconsistent claims.
    diagnostics = model.get("diagnostics")
    if (not isinstance(diagnostics, list)
            or receipt.get("native_diagnostics") != diagnostics
            or receipt.get("native_profile_supported") is not (not diagnostics)):
        raise RuntimeError(f"Inconsistent native coverage evidence: {folder}")


def verify_source_story_product(story: Path, *, identity: str, project: Path | None = None) -> dict:
    """Verify a copied Story closure against its content-addressed Build receipt.

    The Story folder is not named by its hash; the catalog supplies that hash.
    Only when a local authored project is present do we also verify freshness.
    """
    if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity):
        raise RuntimeError("Invalid source-backed Story candidate identity")
    story = Path(story)
    path = story / "candidate.json"
    if story.is_symlink() or path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Missing source-backed Story receipt: {story}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != identity:
        raise RuntimeError(f"Source-backed Story receipt integrity mismatch: {story}")
    receipt = json.loads(raw)
    if receipt.get("schema") != "cinterforge.inform7.build-candidate.v1":
        raise RuntimeError(f"Invalid source-backed Story schema: {story}")
    if project is not None:
        verify_inform7_candidate_source(project, receipt)
    _verify_source_product_payload(story, receipt)
    return receipt


def _last_matching_semantic_candidate(project: Path) -> tuple[dict | None, str]:
    """Read verified World evidence, independently of changing physical overlays.

    This is not live compiler validation. Distinct compiler outputs remain
    ambiguous rather than being selected by modification time.
    """
    from cf.ifserver.engine.build_layout import if_intermediates_root

    root = if_intermediates_root(Path(__file__).resolve().parents[3]) / 'SourceStoryCandidates' / project.name
    if not root.is_dir():
        return None, 'no matching Build candidate'
    expected = inform7_authored_input_sha256(project)
    source = authoritative_ni_source(project)
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    candidates = {}
    for folder in sorted(root.iterdir()):
        if not re.fullmatch(r'[a-f0-9]{64}', folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        if not (folder / 'candidate.json').is_file():
            continue
        receipt = read_inform7_candidate_receipt(folder)
        if (receipt.get('story_id') != project.name
                or receipt.get('authored_input_sha256') != expected
                or receipt.get('source_sha256') != source_digest):
            continue
        verify_inform7_candidate_source(project, receipt)
        blob = read_inform7_candidate_member(folder, receipt, 'semantic.json')
        model = json.loads(blob)
        if (model.get('source_sha256') != source_digest
                or not model.get('compiler_world', {}).get('fresh_translation')):
            raise RuntimeError('Invalid Build semantic provenance: ' + folder.name)
        candidates[hashlib.sha256(blob).hexdigest()] = model
    if len(candidates) == 1:
        return next(iter(candidates.values())), 'matching Build World-index evidence; not live compiler validation'
    return None, ('multiple distinct Build semantic outputs; rebuild to resolve'
                  if candidates else 'no matching Build candidate')


def layout_map_overlay(layout: dict) -> dict:
    """Project logical positions from native layout anchors, not a second file."""
    if not isinstance(layout, dict) or layout.get('schema') != 'cinterforge.world.layout.v2':
        return {}
    places = layout.get('places')
    if not isinstance(places, dict):
        return {}
    rooms = {}
    for key, placement in places.items():
        if not isinstance(key, str) or not isinstance(placement, dict):
            continue
        anchor = placement.get('anchor')
        if isinstance(anchor, list) and len(anchor) == 3 and all(type(v) in (int, float) and math.isfinite(v) for v in anchor):
            rooms[key] = {'location_id': key, 'localXYZ': list(anchor)}
    return {'rooms': rooms, 'groups': {}, 'coordinate_system': {'axes': 'Minecraft XYZ'}}


def inspect_inform7_map(project: Path, *, outline: dict | None = None) -> dict:
    """Reconcile the authored map overlay with source-only room declarations."""
    from cf.ifserver.engine.source_topology import reconcile_inform7_map, reconcile_inform7_inventory
    from cf.ifserver.engine.story_bindings import catalog_identity

    project = Path(project).resolve()
    build_evidence = None
    if outline is None:
        outline, build_evidence = _last_matching_semantic_candidate(project)
        if outline is None:
            outline = inspect_inform7_project(project)
    else:
        source = authoritative_ni_source(project)
        if source is None or hashlib.sha256(source.read_bytes()).hexdigest() != outline.get('source_sha256'):
            raise ValueError('Reconciliation semantic model does not match authored source')
    composition = outline.get('composition') or {}
    declared_map = composition.get('map')
    if declared_map:
        if not isinstance(declared_map, str):
            raise ValueError('Series map must be a relative path')
        relative = Path(declared_map)
        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] != 'Data':
            raise PermissionError('Series map escapes authored Data')
        path = project / relative
        if not path.is_file():
            raise FileNotFoundError(path)
    else:
        paths = [p for p in (authored_member(authored_root(project), 'map.json'), authored_member(authored_root(project), 'map/map.json')) if p.is_file()]
        if not paths and (authored_member(authored_root(project), 'layout.json')).is_file():
            path = authored_member(authored_root(project), 'layout.json')
        else:
            if len(paths) != 1:
                raise RuntimeError(f"Expected one authored map overlay in {project}; found {len(paths)}")
            path = paths[0]
    if not path.resolve().is_relative_to(authored_root(project)):
        raise PermissionError('Map overlay escapes authored Data')
    overlay = json.loads(path.read_text(encoding='utf-8'))
    if path == authored_member(authored_root(project), 'layout.json'):
        overlay = layout_map_overlay(overlay)
        if not overlay:
            raise ValueError('Expected a native layout with named Places')
    result = reconcile_inform7_map(outline, overlay)
    result.update(source_entry='Source/' + outline['source_entry'], map_entry=path.relative_to(project).as_posix(),
                  source_sha256=outline['source_sha256'], evidence=outline['evidence'])
    catalogs = {}
    for name, category, legacy in (('places', 'room', 'rooms'), ('people', 'person', 'characters'), ('things', 'thing', 'objects')):
        paths = [authored_member(authored_root(project), stem + '.json') for stem in (name, legacy)]
        paths = [path for path in paths if path.is_file()]
        if not paths:
            continue
        if len(paths) > 1:
            catalogs[name] = {'error': 'Multiple authored catalog candidates; select authority explicitly'}
            continue
        catalog = paths[0]
        if not catalog.resolve().is_relative_to(project):
            raise PermissionError('Catalog escapes project')
        try:
            payload = json.loads(catalog.read_text(encoding='utf-8'))
            if catalog.stem == name:
                from ServerSDK.Common.InteractiveFiction.StoryEntities import resolve_catalog
                payload = resolve_catalog(authored_root(project), name, payload)
            if isinstance(payload, dict) and isinstance(payload.get('records'), dict):
                # Retain the original record IDs as opaque overlay references.
                payload = list(payload['records'].values())
            if isinstance(payload, list) and catalog.stem == legacy:
                # Reconcile a transient stable-ID projection. Original records,
                # asset references and legacy object keys remain authored.
                payload = [dict(row, id=catalog_identity(row, legacy)) if isinstance(row, dict) else row for row in payload]
            catalogs[name] = reconcile_inform7_inventory(outline, payload, category)
            catalogs[name]['catalog_entry'] = catalog.relative_to(project).as_posix()
        except (ValueError, TypeError) as error:
            catalogs[name] = {'error': str(error)}
    result['catalogs'] = catalogs
    if build_evidence is not None:
        result['build_evidence'] = build_evidence
    if outline.get('compiler_world'):
        result['compiler_world'] = {k: outline['compiler_world'].get(k) for k in ('fresh_translation', 'identity_resolved', 'index_sha256')}
    return result


def require_glulx_pipeline(source: Path) -> None:
    """Reject Inform 7 at legacy Z-machine-only entry points.

    The source-backed producer handles Inform 7 separately. A caller reaching
    this boundary must dispatch to that producer, not bypass the guard.
    """
    raise RuntimeError(
        f"{source}: Inform 7 source requires Glulx/Glulxe. "
        "The legacy Story/Play producer cannot consume source-backed candidates; "
        "refusing legacy Z-code, binary analysis or stale Story output."
    )


def resolve_project_source(project: Path) -> ProjectSource:
    """Resolve exactly one maintained source entry point from Project/Source.

    Selection is format/data driven. We deliberately ignore test/example source
    bundled with libraries and rank candidates by stable story identity. If the
    best semantic score is tied, fail loudly rather than choosing arbitrarily.
    """
    project = Path(project).resolve()
    source_root = project / "Source"
    if not source_root.is_dir():
        raise RuntimeError(f"IF Project has no Source folder: {project}")

    ni_source = authoritative_ni_source(project)
    if ni_source is not None:
        return ProjectSource(kind="inform7", source=ni_source, source_root=source_root)

    search_root = source_root / 'Code' if organized_source(source_root) else source_root
    candidates = [
        path
        for path in search_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in SOURCE_SUFFIXES
        and not _is_generated_source_copy(path, source_root)
    ]
    if not candidates:
        raise RuntimeError(f"IF Project has no supported source under {source_root}")

    ranked = sorted(
        ((_source_score(path, source_root, project.name), path) for path in candidates),
        key=lambda row: row[0],
        reverse=True,
    )
    best_score, best = ranked[0]
    semantic_score = best_score[:2]
    tied = [path for score, path in ranked if score[:2] == semantic_score]
    if len(tied) > 1:
        raise RuntimeError(
            f"IF Project source is ambiguous for {project.name}: "
            f"{[path.relative_to(source_root).as_posix() for path in tied]}"
        )

    suffix = best.suffix.casefold()
    kind = "inform7" if suffix in {".ni", ".i7"} else ("inform6" if suffix == ".inf" else "zil")
    return ProjectSource(kind=kind, source=best, source_root=source_root)


def source_tree_sha256(source_root: Path) -> str:
    """Hash the maintained IF source tree without machine-specific path data."""
    source_root = Path(source_root).resolve()
    digest = hashlib.sha256()
    files = sorted(
        path for path in source_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in SOURCE_SUFFIXES
        and not _is_generated_source_copy(path, source_root)
    )
    for path in files:
        relative = path.relative_to(source_root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        data = path.read_bytes()
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def find_source_runtime(project: Path) -> Path | None:
    """Return a single intentional source-side runtime, if one exists."""
    source_root = Path(project).resolve() / "Source"
    if not source_root.is_dir():
        return None

    release = source_root / "Release"
    release_candidates = []
    if release.is_dir():
        release_candidates = [
            path for path in release.iterdir()
            if path.is_file() and path.suffix.casefold() in RUNTIME_SUFFIXES
        ]
    if len(release_candidates) == 1:
        return release_candidates[0]
    if len(release_candidates) > 1:
        raise RuntimeError(f"Project Source/Release contains multiple runtimes: {release_candidates}")

    # Historical ZIL repositories conventionally keep their curated binary in a
    # COMPILED folder beside the source. This is source provenance, not a hidden
    # product fallback, and lets the Project launch before a local rebuild.
    compiled_candidates = [
        path for path in source_root.rglob("*")
        if path.is_file()
        and path.suffix.casefold() in RUNTIME_SUFFIXES
        and "compiled" in {part.casefold() for part in path.relative_to(source_root).parts[:-1]}
    ]
    if len(compiled_candidates) == 1:
        return compiled_candidates[0]
    if len(compiled_candidates) > 1:
        raise RuntimeError(f"Project Source contains multiple curated COMPILED runtimes: {compiled_candidates}")
    return None


def build_project_source_runtime(project: Path, output_root: Path) -> Path:
    """Prepare the Project runtime in disposable launch scratch.

    Inform source is compiled. ZIL is never compiled here: ZIL projects require
    a checked-in compiled runtime and use their source only for world-data mining.
    """
    resolved = resolve_project_source(project)
    output_root = Path(output_root).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    from cf.ifserver.maintenance import update_data

    if resolved.kind == "inform7":
        if resolved.source.suffix.casefold() == ".ni":
            require_glulx_pipeline(resolved.source)
        output = output_root / f"{project.name}.zblorb"
        runtime = update_data.compile_inform7(resolved.source_root, resolved.source, output)
    elif resolved.kind == "inform6":
        output = output_root / f"{project.name}.z8"
        runtime = update_data.compile_inform6(resolved.source, output)
    elif resolved.kind == "zil":
        # ZIL is source-analysis input, not a source-build format in IFPlayer.
        # Historical ZIL projects must carry their already-compiled Z-machine
        # runtime. Build mines the ZIL for authored world structure while the
        # existing runtime remains executable authority.
        existing_runtime = find_source_runtime(project)
        if existing_runtime is None:
            raise RuntimeError(
                f"ZIL Project requires an existing compiled Z-machine story under Source/Release "
                f"or a Source/.../COMPILED folder: {project}. CinterForge does not compile ZIL."
            )
        output = output_root / existing_runtime.name
        shutil.copy2(existing_runtime, output)
        runtime = output
    else:
        raise RuntimeError(f"Unsupported IF Project source kind: {resolved.kind}")

    # This disposable receipt proves which current Project Source produced the
    # runtime. It contains only portable identity/hashes, never absolute paths.
    receipt = {
        "story_id": project.name,
        "source_kind": resolved.kind,
        "source_entry": resolved.source.relative_to(resolved.source_root).as_posix(),
        "source_tree_sha256": source_tree_sha256(resolved.source_root),
        "runtime_sha256": hashlib.sha256(Path(runtime).read_bytes()).hexdigest(),
    }
    (output_root / "SourceBuild.json").write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return Path(runtime)
