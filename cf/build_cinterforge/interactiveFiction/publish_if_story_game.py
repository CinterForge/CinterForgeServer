#!/usr/bin/env python3
"""Publish the selected built Story Site with its embedded playable Game."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parents[3]
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, hashlib, json, os, re, shutil
from pathlib import Path


DEFAULT_PROVIDER='cloudflare_r2_usdz'
DEFAULT_PREFIX='interactive-fiction/games'


def _config_path(explicit:Path|None)->Path:
    candidates=[]
    if explicit: candidates.append(explicit.expanduser())
    env=os.environ.get('CINTERFORGE_CONFIG','').strip()
    if env: candidates.append(Path(env).expanduser())
    candidates += [Path.home()/'cfdev'/'config.json', Path.home()/'dev'/'config.json']
    for p in candidates:
        if p.is_file(): return p.resolve()
    raise RuntimeError('Cloudflare config not found (set CINTERFORGE_CONFIG or use ~/cfdev/config.json)')


def _provider_config(config:Path, provider:str)->dict:
    data=json.loads(config.read_text(encoding='utf-8'))
    providers=data.get('providers') if isinstance(data,dict) else None
    cfg=providers.get(provider) if isinstance(providers,dict) else None
    if not isinstance(cfg,dict) and isinstance(data,dict): cfg=data.get(provider)
    if not isinstance(cfg,dict): raise RuntimeError(f'Cloudflare provider {provider!r} not found in {config}')
    merged=dict(cfg)
    for key in ('env','environment'):
        nested=cfg.get(key)
        if isinstance(nested,dict): merged.update(nested)
    return merged


def _public_base(cfg:dict)->str:
    explicit=os.environ.get('CINTERFORGE_IF_GAMES_PUBLIC_BASE_URL','').strip().rstrip('/')
    if explicit: return explicit
    asset_base=os.environ.get('CINTERFORGE_IF_ASSETS_PUBLIC_BASE_URL','').strip().rstrip('/')
    if asset_base: return asset_base[:-7] if asset_base.endswith('/assets') else asset_base
    for key in ('public_base_url','publicBaseUrl','CINTERFORGE_CLOUDFLARE_R2_USDZ_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_DEV_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_JSON_PUBLIC_BASE_URL','CINTERFORGE_CLOUDFLARE_R2_PUBLIC_BASE_URL'):
        value=str(cfg.get(key) or '').strip().rstrip('/')
        if value: return value
    raise RuntimeError('Cloudflare provider has no public base URL')



def stage_public_project(project: Path, approval: Path, destination: Path) -> dict:
    """Stage an explicitly reviewed, read-only project snapshot for the browser.

    The Game publish path stays unchanged. A Game already being public does
    not grant permission to expose its authored Source or generated Site.
    """
    project = Path(project)
    approval = json.loads(Path(approval).read_text(encoding='utf-8'))
    if (approval.get('schema') != 'cinterforge.project.approved.v1'
            or approval.get('story_id') != project.name
            or approval.get('redistribution_approved') is not True
            or not isinstance(approval.get('files'),list) or not approval['files']):
        raise ValueError('Explicit reviewed project file list required')
    if not re.fullmatch(r'STORY-[A-Za-z0-9_-]+',project.name) or any(p.is_symlink() for p in (project,*project.parents)):
        raise ValueError('Unsafe project root')
    if destination.exists(): raise FileExistsError(destination)
    members=[]; seen=set()
    for name in approval['files']:
        if not isinstance(name,str) or '\\' in name or '\x00' in name: raise ValueError('Invalid approved path')
        parts=name.split('/')
        if (len(parts)<2 or parts[0] not in ('Source','Game','Site') or name in seen
                or any(not part or part.startswith('.') or part in ('Intermediates','__pycache__','__MACOSX') for part in parts)):
            raise ValueError('Invalid approved project path: '+name)
        source=project.joinpath(*parts)
        if not source.is_file() or any(p.is_symlink() for p in (source,*source.parents)) or not source.resolve().is_relative_to(project.resolve()) or source.stat().st_size>64*1024*1024:
            raise ValueError('Unsafe or unavailable approved project file: '+name)
        seen.add(name); members.append((name,source))
    destination.mkdir(parents=True)
    try:
        files=[]
        for name,source in sorted(members):
            raw=source.read_bytes()
            if len(raw)>64*1024*1024: raise ValueError('Approved project file exceeds 64 MiB')
            target=destination/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
            files.append({'path':name,'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
        # Compute the existing semantic tree from ONLY the reviewed snapshot.
        # A partial approval still has the real ordinary Explorer and previews.
        from cf.ifserver.data.story_workspace import workspace_index
        try: current=workspace_index(destination)
        except (OSError,ValueError,KeyError): current=None
        if current:
            for rows in current.get('groups',{}).values():
                for row in rows: row['can_attach_reward']=False
        workspace={'current':current,'sources':['/'+name for name in sorted(seen) if name.startswith('Source/') and name.lower().endswith('.ni')]}
        manifest={'schema':'cinterforge.project.public.v1','story_id':project.name,'files':files,'workspace':workspace}
        (destination/'manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
        return manifest
    except BaseException:
        shutil.rmtree(destination)
        raise



def _project(project: Path) -> Path:
    project = Path(project).expanduser()
    if (not project.is_absolute() or not re.fullmatch(r'STORY-[A-Za-z0-9][A-Za-z0-9_-]*', project.name)
            or not project.is_dir() or any(p.is_symlink() for p in (project, *project.parents))):
        raise ValueError(f'Invalid selected Story project: {project}')
    return project.resolve()


def _inventory(site: Path) -> dict[str, Path]:
    """Select generated public members only; never stage another Site copy."""
    if site.is_symlink() or not site.is_dir():
        raise RuntimeError(f'Build the Story before publishing: {site}')
    files = {}
    ignored = {'.DS_Store', 'Thumbs.db', 'desktop.ini', 'Icon\r', '__MACOSX'}
    private = {'source', 'intermediates', 'validation', 'sitebuild', 'authoring', 'server',
               '__pycache__', 'worlddata', 'assets'}
    suffixes = {'.ni', '.i7x', '.inf', '.rive', '.py', '.pyc', '.sh', '.bat', '.ps1',
                '.zip', '.tar', '.gz', '.log', '.pem', '.key', '.env', '.bak', '.tmp', '.partial'}
    for path in sorted(site.rglob('*')):
        rel = path.relative_to(site)
        if path.is_symlink():
            raise RuntimeError(f'Private or scratch member in Story Site: {rel}')
        if any(part in ignored or part.startswith('._') for part in rel.parts):
            continue
        if (any(part.startswith('.') or part.casefold() in private for part in rel.parts)
                or path.suffix.casefold() in suffixes):
            raise RuntimeError(f'Private or scratch member in Story Site: {rel}')
        if path.is_file():
            files[rel.as_posix()] = path
        elif not path.is_dir():
            raise RuntimeError(f'Unsupported Story Site member: {rel}')
    return files


def _validated_site(project: Path) -> tuple[dict, dict[str, Path]]:
    from cf.build_cinterforge.interactiveFiction.build_if_packs import _validate_pack
    from cf.ifserver.data.project_source import verify_inform7_candidate_source
    site = project / 'Site'
    files = _inventory(site)
    required = {'index.html', 'play.html', 'site-manifest.json', 'Game/index.html', 'Game/manifest.json'}
    if not required <= files.keys():
        raise RuntimeError('Build the Story before publishing: missing Site or playable Game')
    manifest = json.loads(files['site-manifest.json'].read_text(encoding='utf-8'))
    game = json.loads(files['Game/manifest.json'].read_text(encoding='utf-8'))
    if (manifest.get('schema') != 'cinterforge.story.site.v1' or manifest.get('game_entry') != 'Game/index.html'
            or game.get('story_id') != project.name or game.get('presentation') != 'terminal'
            or game.get('interpreter') != 'glulxe'):
        raise RuntimeError('Invalid Site/Game identity; rebuild the Story')
    _validate_pack(site / 'Game', project.name)
    # Terminal validation already verified every sealed Game member. Only
    # the authored-input freshness check remains; do not hash the Game twice.
    receipt = json.loads(files['Game/Story/candidate.json'].read_text(encoding='utf-8'))
    verify_inform7_candidate_source(project, receipt)
    if receipt.get('source_sha256') != manifest.get('source_sha256'):
        raise RuntimeError('Site and Game source mismatch; rebuild the Story')
    return manifest, files


def _remote_keys(remote: dict, prefix: str) -> None:
    # Never act on an object outside the exact selected Story and channel.
    if any(row.get('key') != prefix + '/' + rel for rel, row in remote.items()):
        raise RuntimeError(f'Unexpected remote object outside Story prefix: {prefix}')


def _md5(path: Path) -> str:
    h = hashlib.md5(usedforsecurity=False)
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _connection(channel: str, config: Path | None, provider: str):
    from cf.build_cinterforge.publishing import content_catalog, cloudflare_r2_sync as r2
    if os.environ.get('CINTERFORGE_SETUP_DISABLE_UPLOADS') == '1':
        raise RuntimeError('Publication disabled for Setup/tester')
    route = content_catalog.destination(channel)
    # The transport owns config discovery and selects the exact channel bucket.
    cfg = r2._load_config(config or Path.home() / 'cfdev/config.json', provider, required_bucket=route['bucket'])
    return route, cfg


def publish(project: Path, *, channel: str, config: Path | None = None, provider: str = 'auto') -> str:
    from cf.build_cinterforge.publishing import content_catalog, cloudflare_r2_sync as r2
    project = _project(project)
    manifest, files = _validated_site(project)
    route, cfg = _connection(channel, config, provider)
    prefix = route['games'] + '/' + project.name
    print(f'[story-publish] {channel}: {cfg["bucket"]}/{prefix} ({len(files)} files)', flush=True)
    games, etag_revision = content_catalog.read_games(cfg, route)
    remote = r2._list_remote(cfg, prefix)
    _remote_keys(remote, prefix)
    # No timestamped releases or upload cache in Site. Same-content members
    # are reused; unknown/multipart ETags never imply equality by size alone.
    digests = {}
    for rel, path in files.items():
        old = remote.get(rel, {})
        etag = str(old.get('etag', '')).strip('"').lower()
        if old.get('size') == path.stat().st_size and re.fullmatch(r'[0-9a-f]{32}', etag):
            digests[rel] = _md5(path)
            if digests[rel] == etag:
                continue
        r2._put_file(cfg, prefix + '/' + rel, path)
    verified = r2._list_remote(cfg, prefix)
    _remote_keys(verified, prefix)
    for rel, path in files.items():
        row = verified.get(rel, {})
        etag = str(row.get('etag', '')).strip('"').lower()
        if (row.get('size') != path.stat().st_size or
                (re.fullmatch(r'[0-9a-f]{32}', etag) and (digests.get(rel) or _md5(path)) != etag)):
            raise RuntimeError(f'Story upload verification failed: {rel}')
    for rel in sorted(verified.keys() - files.keys()):
        r2._delete(cfg, prefix + '/' + rel)
    # Register only a complete verified Site. Conditional catalog writes avoid
    # losing a concurrent publisher's other Story entries.
    games[project.name] = {'title': manifest.get('title') or project.name,
                           'site': '/' + prefix + '/index.html', 'game': '/' + prefix + '/Game/index.html'}
    content_catalog.write_landing(cfg, channel, route)
    content_catalog.write_games(cfg, route, games, etag_revision)
    url = route['domain'] + '/' + prefix + '/index.html'
    print(f'[story-publish] URL {url}', flush=True)
    return url


def unpublish(project: Path, *, channel: str, config: Path | None = None, provider: str = 'auto') -> None:
    from cf.build_cinterforge.publishing import content_catalog, cloudflare_r2_sync as r2
    project = _project(project)
    route, cfg = _connection(channel, config, provider)
    prefix = route['games'] + '/' + project.name
    remote = r2._list_remote(cfg, prefix)
    _remote_keys(remote, prefix)
    games, etag = content_catalog.read_games(cfg, route)
    if project.name in games:
        del games[project.name]
        content_catalog.write_games(cfg, route, games, etag)
    for rel in sorted(remote):
        r2._delete(cfg, prefix + '/' + rel)
    if r2._list_remote(cfg, prefix):
        raise RuntimeError(f'Story unpublish incomplete: {prefix}')
    print(f'[story-unpublish] Removed {channel}: {project.name}', flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--project', type=Path, required=True)
    ap.add_argument('--config', type=Path)
    ap.add_argument('--channel', choices=('internal', 'beta', 'release'), required=True)
    ap.add_argument('--provider', default='auto')
    ap.add_argument('--unpublish', action='store_true')
    a = ap.parse_args(argv)
    if not a.unpublish:
        from cf.hosted.federation_publish import require_live
        require_live()
    operation = unpublish if a.unpublish else publish
    operation(a.project, channel=a.channel, config=a.config, provider=a.provider)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
