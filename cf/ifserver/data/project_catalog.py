"""Filesystem-authoritative IF Project catalog and generated Play snapshots."""
from __future__ import annotations
from cf.ifserver.data.project_paths import authored_root
import json, shutil
from pathlib import Path
from .project_paths import project_semantic_root, project_game_root

EXCLUDED_PROJECTS: set[str] = set()


EDITOR_SOURCE_SUFFIXES = {".inf", ".ni", ".i7", ".zil"}
EDITOR_NATIVE_PROJECTS: set[str] = set()


def generated_source_roots(root: Path, story_id: str) -> list[Path]:
    # Retained as an API boundary for older callers. Generated/acquired source is
    # no longer an editor authority; it must be materialized into Projects first.
    return []


def editor_source_roots(project: Path, root: Path) -> list[Path]:
    return [project / "Source"]


def _has_supported_editor_source(project: Path, root: Path) -> bool:
    if project.name in EDITOR_NATIVE_PROJECTS:
        return True
    roots = editor_source_roots(project, root)
    for source_root in roots:
        if not source_root.is_dir():
            continue
        for candidate in source_root.rglob("*"):
            if candidate.is_file() and candidate.suffix.casefold() in EDITOR_SOURCE_SUFFIXES:
                return True
    return False


def _project_type(project: Path) -> str:
    manifest = project / "Project" / "metaproject.json"
    if not manifest.is_file():
        return "Story"
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Story"
    if payload.get("schema") == "cinterforge.if.project.v1" and payload.get("project_type") == "Series":
        return "Series"
    return "Story"


def _has_editor_launch_runtime(project: Path) -> bool:
    if _project_type(project) == "Series":
        return True
    for runtime_root in (project_semantic_root(project), project / "Source" / "Release"):
        if runtime_root.is_dir() and any(
            candidate.is_file() and (candidate.suffix.casefold() in {f".z{i}" for i in range(1, 9)} or candidate.suffix.casefold() in {".zblorb", ".ulx"})
            for candidate in runtime_root.rglob("*")
        ):
            return True
    return False


def _project_story_root(ifplayer_root: Path | None = None) -> Path:
    # Explicit roots are retained for isolated tests/fixtures. Production owns
    # mutable projects under Builds, never under the IFPlayer implementation.
    if ifplayer_root is not None:
        return Path(ifplayer_root).resolve() / "Story"
    from .project_paths import story_root
    return story_root().resolve()


def editor_project_ids(*, ifplayer_root: Path | None = None) -> set[str]:
    root = Path(ifplayer_root or _ifplayer_root()).resolve()
    story_root = _project_story_root(ifplayer_root)
    return {
        project.name
        for project in story_root.glob("STORY-*")
        if project.is_dir() and _has_supported_editor_source(project, root)
    }


def _ifplayer_root() -> Path:
    from cf.ifserver.engine.build_layout import if_browser_code_root
    return if_browser_code_root() / "IFPlayer"


def _display_name(story_id: str) -> str:
    name = story_id[6:] if story_id.startswith('STORY-') else story_id
    return name.replace('-', ' ')



def _agatha_pack_roots(repo: Path) -> list[Path]:
    """Discover authored Assistant Packs in source, never generated Builds."""
    conventional = (
        repo / "CinterForgePlugins" / "Assistants" / "Agatha Assistant" / "Packs",
        repo / "CinterForgePlugins" / "Agatha Assistant" / "Packs",
        repo.parent / "CinterForgePlugins" / "Assistants" / "Agatha Assistant" / "Packs",
        repo.parent / "CinterForgePlugins" / "Agatha Assistant" / "Packs",
        repo / "Agatha Assistant" / "Packs",
    )
    found: list[Path] = []
    seen: set[Path] = set()
    for candidate in conventional:
        resolved = candidate.resolve()
        if resolved.is_dir() and resolved not in seen:
            found.append(resolved)
            seen.add(resolved)

    # Developer trees have moved the plugin root more than once. Keep discovery
    # bounded to the repository and its immediate source parent, and require the
    # exact authored Agatha Assistant/Packs suffix rather than guessing by story.
    for search_root in (repo, repo.parent):
        if not search_root.is_dir():
            continue
        try:
            candidates = search_root.glob("*/**/Agatha Assistant/Packs")
            for candidate in candidates:
                resolved = candidate.resolve()
                if resolved.is_dir() and resolved not in seen:
                    found.append(resolved)
                    seen.add(resolved)
        except OSError:
            continue
    return found


def sync_authored_thumbnails(*, ifplayer_root: Path | None = None) -> list[Path]:
    """Refresh Project launcher thumbnails from the newest Agatha-authored Pack art."""
    root = Path(ifplayer_root or _ifplayer_root()).resolve()
    project_root = _project_story_root(ifplayer_root)
    from cf.io.CinterIO import cinterforgeWorkspaceRootPath
    repo = cinterforgeWorkspaceRootPath()
    assistant_pack_roots = _agatha_pack_roots(repo)
    if not assistant_pack_roots:
        print(f"[ifplayer] Agatha thumbnail source not found under {repo} or {repo.parent}", flush=True)
        return []

    written: list[Path] = []
    names = ("thumbnail.png", "thumbnail.jpg", "thumbnail.jpeg", "thumbnail.svg")
    for project in sorted(project_root.glob("STORY-*"), key=lambda path: path.name.casefold()):
        authored_candidates = [
            pack_root / project.name / name
            for pack_root in assistant_pack_roots
            for name in names
            if (pack_root / project.name / name).is_file()
        ]
        if not authored_candidates:
            continue
        # If both authored and staged copies exist, the newest actual artwork wins.
        authored = max(authored_candidates, key=lambda path: path.stat().st_mtime_ns)
        for name in names:
            stale = project / name
            if stale.is_file() and stale.name != authored.name:
                stale.unlink()
        destination = project / authored.name
        authored_mtime = authored.stat().st_mtime_ns
        destination_mtime = destination.stat().st_mtime_ns if destination.is_file() else -1
        if not destination.is_file() or authored_mtime > destination_mtime:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(authored, destination)
            written.append(destination)
            print(f"[ifplayer] refreshed thumbnail {project.name}: {authored} -> {destination}", flush=True)
    return written

def generate_projects_manifest(*, ifplayer_root: Path | None = None, mode: str = "editor", publish: bool = True, include_files: bool = True) -> dict:
    root = Path(ifplayer_root or _ifplayer_root()).resolve()
    story_root = _project_story_root(ifplayer_root)
    # Thumbnail synchronization is an explicit catalog-start/build operation.
    # Manifest reads must stay cheap: /host/projects can be requested repeatedly
    # by the browser and must never rescan Agatha or copy files.
    projects = []
    for project in sorted(story_root.glob('STORY-*'), key=lambda p: p.name.casefold()):
        if not project.is_dir() or project.name in EXCLUDED_PROJECTS:
            continue
        play = project_game_root(project)
        if str(mode).casefold() == "editor":
            if not _has_supported_editor_source(project, root):
                continue
        elif str(mode).casefold() == "player":
            runtime_roots = (project_semantic_root(project), project / "Source" / "Release")
            runnable = any(
                candidate.is_file() and (candidate.suffix.casefold() in {f".z{i}" for i in range(1, 9)} or candidate.suffix.casefold() in {".zblorb", ".ulx"})
                for runtime_root in runtime_roots if runtime_root.is_dir()
                for candidate in runtime_root.rglob("*")
            )
            if not runnable and _project_type(project) != "Series" and not (play / "index.html").is_file():
                continue
        else:
            raise ValueError(f"Unknown IF project catalog mode: {mode}")
        thumbnail_candidates = (project/'thumbnail.png', project/'thumbnail.jpg', project/'thumbnail.jpeg', project/'thumbnail.svg')
        thumb = next((candidate for candidate in thumbnail_candidates if candidate.is_file()), None)
        thumb_rel = thumb.relative_to(story_root).as_posix() if thumb is not None else ''
        project_files=[]
        play_files=[]
        if include_files:
            for top in ('Source','Data','Site') if project_semantic_root(project).name=='Intermediates' else ('Source','Data','Story'):
                base=project/top
                if base.is_dir():
                    project_files.extend(
                        f'{top}/{q.relative_to(base).as_posix()}'
                        for q in sorted(base.rglob('*'))
                        if q.is_file() and q.name not in {'.DS_Store'}
                    )
            if play.is_dir():
                play_files=[
                    q.relative_to(play).as_posix()
                    for q in sorted(play.rglob('*'))
                    if q.is_file()
                    and q.name not in {'.DS_Store'}
                    and 'Assets' not in q.relative_to(play).parts
                ]
        series_manifest = project / 'Project' / 'metaproject.json'
        project_type = 'Story'
        story_ids = [project.name]
        if series_manifest.is_file():
            try:
                series_payload = json.loads(series_manifest.read_text(encoding='utf-8'))
                if series_payload.get('schema') == 'cinterforge.if.project.v1' and series_payload.get('project_type') == 'Series':
                    project_type = 'Series'
                    story_ids = [str(row.get('story_id') or '') for row in series_payload.get('stories', []) if isinstance(row, dict) and str(row.get('story_id') or '')]
            except (OSError, ValueError):
                pass
        projects.append({
            'id': project.name,
            'title': _display_name(project.name),
            'project_type': project_type,
            'story_ids': story_ids,
            'project': project.name,
            'play': f'{project.name}/{play.name}',
            'has_play': (play/'index.html').is_file(),
            'has_project': (project/'Source').is_dir() and (authored_root(project)).is_dir() and project_semantic_root(project).is_dir(),
            'thumbnail': thumb_rel,
            'files': project_files,
            'play_files': play_files,
        })
    payload={'schema':'cinterforge.if.projects.v1','default':'STORY-Dracula','projects':projects}
    # Runtime catalog reads are projections and must never dirty checked-in source.
    # Explicit build/update-data callers may still request a published file://
    # catalog by leaving publish=True. IFPlayer launch and /host/projects pass
    # publish=False and consume this payload in memory.
    if publish:
        story_root.mkdir(parents=True, exist_ok=True)
        json_text=json.dumps(payload,indent=2,ensure_ascii=False)+'\n'
        js_text='window.CINTERFORGE_IF_PROJECTS = '+json.dumps(payload,ensure_ascii=False,separators=(',',':'))+';\n'
        (story_root/'projects.json').write_text(json_text,encoding='utf-8')
        (story_root/'projects.js').write_text(js_text,encoding='utf-8')
        # Published Play snapshots can open directly under file://.
        for row in projects:
            game_story=project_game_root(story_root/row['project'])/'Story'
            if game_story.is_dir():
                (game_story/'projects.json').write_text(json_text,encoding='utf-8')
                (game_story/'projects.js').write_text(js_text,encoding='utf-8')
    return payload


def publish_play_snapshot(product: Path, project: Path) -> Path:
    """Atomically publish the checked-in Player-only Play cache.

    ProductStaging is intentionally editor-capable, but Project/Play is the
    distributable game closure.  Never duplicate authoring/server sources or
    the editor entry point into each checked-in Play snapshot.  Shared Assets
    also remain external and are supplied by the Player asset-sync path.
    """
    product=Path(product).resolve(); project=Path(project).resolve()
    game_dirs=('Runtime','Story','Style','Media')
    required=[product/'ifplayer.html',*(product/name for name in game_dirs)]
    missing=[path.name for path in required if not path.exists()]
    if missing:
        raise RuntimeError(f'Cannot publish incomplete IF Game product {product}: missing {missing}')
    destination=project_game_root(project); temp=project/(destination.name+'.tmp')
    if temp.exists(): shutil.rmtree(temp)
    temp.mkdir(parents=True)
    shutil.copy2(product/'ifplayer.html',temp/'index.html')
    for name in game_dirs:
        shutil.copytree(product/name,temp/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store'))
    forbidden=('Assets','Authoring','Server','ifeditor.html')
    leaked=[name for name in forbidden if (temp/name).exists()]
    if leaked:
        raise RuntimeError(f'Play snapshot contains non-shipping content: {leaked}')
    # Product file:// bundles normally embed Pack Assets. Play snapshots must not:
    # rebuild that adapter from Story/settings only so the external Assets grant
    # remains authoritative locally.
    from cf.build_cinterforge.interactiveFiction.stage_if_story_products import _write_file_resource_bundle
    _write_file_resource_bundle(temp, include_assets=False)
    # Project/Play thumbnails are authored presentation content. Build must never
    # overwrite them. Preserve any existing Play thumbnail across the atomic
    # snapshot replacement, and seed generated graph art only when no authored
    # thumbnail exists at that catalog level yet.
    thumbnail_names=('thumbnail.svg','thumbnail.jpg','thumbnail.png')
    existing_game_thumb=next((destination/name for name in thumbnail_names if (destination/name).is_file()),None)
    if existing_game_thumb is not None:
        shutil.copy2(existing_game_thumb,temp/existing_game_thumb.name)
    graph_thumb=temp/'Story'/'world_svg.svg'
    if graph_thumb.is_file():
        if existing_game_thumb is None:
            shutil.copy2(graph_thumb,temp/'thumbnail.svg')
        existing_project_thumb=next((project/name for name in thumbnail_names if (project/name).is_file()),None)
        if existing_project_thumb is None:
            shutil.copy2(graph_thumb,project/'thumbnail.svg')
    if destination.exists(): shutil.rmtree(destination)
    temp.rename(destination)
    return destination
