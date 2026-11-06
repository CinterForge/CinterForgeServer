from __future__ import annotations
import contextlib
import io
import getpass, hashlib, json, os, platform, shutil, subprocess, sys, tempfile, threading, time, urllib.error
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA='cinterforge.collaboration.resources.v1'
_LOCK=threading.RLock(); _SYNC_RUN_LOCK=threading.Lock(); _INITIAL_PULL_LOCK=threading.Lock(); _THREAD=None; _LAUNCH_PULL_THREAD=None; _STOP=threading.Event(); _INITIAL_PULL_DONE=False
_STATE={'state':'idle','message':'','last_sync':0.0,'last_remote_check':0.0,'pending':False,'changes':[],'conflicts':[],'error':''}
_DEBOUNCE=3.0; _REMOTE_INTERVAL=60.0; _REMOTE_ETAGS={}
_DIRTY_DATASETS=set()
# Explicit semantic commits may scope a dataset to exact relative paths.
# None means an explicit whole-dataset commit; a set means only those paths.
_DIRTY_PATHS={}
_DIRTY_AT=0.0
_APPROVED_ASSET_CONFLICTS:set[str]=set()

def _repo()->Path:
    # .../CinterForgeServer/cinter/ifplayer/collaboration_sync.py -> repo
    return Path(__file__).resolve().parents[5]
def _starter()->Path:
    # Collaboration owns the one persistent local WorldData tree. Story/Data is
    # package/build seed input only and must never participate in runtime sync.
    return (_repo()/'Builds'/'InteractiveFiction'/'Authoring'/'WorldData').resolve()
def _state_dir()->Path:
    p=_repo()/'Builds'/'Manifest'/'CollaborationSync'; p.mkdir(parents=True,exist_ok=True); return p
def _tool_dir(name:str)->Path:
    p=_repo()/'Builds'/'InteractiveFiction'/'ToolBundles'/'CollaborationSync'/name; p.mkdir(parents=True,exist_ok=True); return p

def _sha(path:Path)->str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def _safe(rel:str)->Path:
    p=PurePosixPath(rel)
    if p.is_absolute() or '..' in p.parts: raise ValueError(rel)
    # Collaboration manifests are shared across macOS and Windows. A stray CR/LF
    # in a POSIX filename is legal on macOS but makes the corresponding Windows
    # destination invalid (WinError 123). Canonicalize only line-ending control
    # characters here; do not broadly rewrite authored filenames.
    parts=[]
    for part in p.parts:
        clean=part.replace('\r','').replace('\n','')
        if not clean:
            raise ValueError(f'invalid collaboration path component: {rel!r}')
        parts.append(clean)
    return Path(*parts)
def _authoring_world_data_root()->Path:
    return (_repo()/'Builds'/'InteractiveFiction'/'Authoring'/'WorldData').resolve()

def _ifstarter_local_path(relative:str)->Path:
    """Resolve a collaboration WorldData path into the authored local tree.

    Current runtime saves may identify a file as
    ``Runtime/<story>/WorldData/<file>`` while the collaboration manifest stores
    the story-owned form ``<story>/WorldData/<file>``.  Both names refer to the
    same authoritative Authoring/WorldData/<story>/<file> bytes.
    """
    rel=PurePosixPath(str(relative or '').replace('\\','/'))
    if rel.is_absolute() or '..' in rel.parts:
        raise ValueError(f'invalid WorldData collaboration path: {relative!r}')

    parts=rel.parts
    if len(parts)>=4 and parts[0]=='Runtime' and parts[2]=='WorldData':
        story=parts[1]
        payload_parts=parts[3:]
    elif len(parts)>=3 and parts[1]=='WorldData':
        story=parts[0]
        payload_parts=parts[2:]
    else:
        raise ValueError(f'invalid WorldData collaboration path: {relative!r}')

    if not story or not story.startswith('STORY-') or not payload_parts or any(not part for part in payload_parts):
        raise ValueError(f'invalid WorldData collaboration path: {relative!r}')

    return _authoring_world_data_root()/story/Path(*payload_parts)

def _files(root:Path):
    if root.resolve()==_starter():
        if not root.is_dir(): return
        world_files = {'rooms.json','objects.json','characters.json','puzzles.json','grammar.json','vocabulary.json','physics.json','map.json','map_shell.json'}
        for story in sorted(root.glob('STORY-*'), key=lambda q:q.name.casefold()):
            if not story.is_dir():
                continue
            for p in sorted(story.rglob('*'), key=lambda q:q.relative_to(story).as_posix().casefold()):
                if not p.is_file():
                    continue
                local = p.relative_to(story)
                if any(x in {'__pycache__','__MACOSX','.DS_Store','resource_manifest.json'} or x.startswith('._') for x in local.parts):
                    continue
                if not (len(local.parts) == 1 and local.name in world_files) and local.as_posix() != 'map/map.json':
                    continue
                yield (PurePosixPath(story.name)/'WorldData'/PurePosixPath(local.as_posix())).as_posix(), p
        return
    if not root.is_dir(): return
    for p in sorted(root.rglob('*'),key=lambda q:q.relative_to(root).as_posix().casefold()):
        if not p.is_file(): continue
        parts=p.relative_to(root).parts
        if any(x in {'__pycache__','__MACOSX','.DS_Store','resource_manifest.json'} or x.startswith('._') for x in parts): continue
        if 'WorldData' not in parts: continue
        yield p.relative_to(root).as_posix(),p

def _snapshot(root:Path)->dict[str,str]:
    return {rel:_sha(p) for rel,p in _files(root)} if root.is_dir() else {}
def _manifest_path(name:str)->Path: return _state_dir()/f'{name}.json'
def _load_previous_state(name:str)->tuple[dict[str,str],str]:
    p=_manifest_path(name)
    try:
        payload=json.loads(p.read_text())
        return dict(payload.get('files') or {}),str(payload.get('remote_revision') or '')
    except Exception:
        return {},''

def _load_previous(name:str)->dict[str,str]:
    return _load_previous_state(name)[0]
def _save_previous(name:str, files:dict[str,str], remote_revision:str='')->None:
    _manifest_path(name).write_text(json.dumps({'schema':SCHEMA,'files':files,'remote_revision':remote_revision,'saved_at':time.time()},indent=2,sort_keys=True)+'\n')

def _r2_config():
    # Collaboration reads use the same authenticated R2 provider/configuration as
    # the already-proven publish path.  The dev CDN is not an authenticated API
    # and may legitimately return 403 for these collaboration objects.
    from cinter.build_cinterforge.publishing import cloudflare_r2_sync as r2
    config=Path(os.environ.get('CINTERFORGE_CONFIG_JSON') or (Path.home()/'cfdev'/'config.json'))
    if not config.is_file():
        alt=Path.home()/'dev'/'config.json'; config=alt if alt.is_file() else config
    provider=os.environ.get('CINTERFORGE_ASSETS_CLOUDFLARE_PROVIDER','cloudflare_r2_usdz')
    cache_key=(str(config.expanduser()),str(provider))
    cached=getattr(_r2_config,'_cache',{}).get(cache_key)
    if cached is not None:return cached
    with contextlib.redirect_stdout(io.StringIO()):
        cfg=r2._load_config(config,provider)
    result=(r2,cfg)
    cache=getattr(_r2_config,'_cache',{});cache[cache_key]=result;_r2_config._cache=cache
    return result

def _r2_key(prefix:str, relative:str)->str:
    return '/'.join(x.strip('/') for x in (prefix,relative) if x and x.strip('/'))

def _remote_manifest(prefix:str)->dict|None:
    r2,cfg=_r2_config(); key=_r2_key(prefix,'resource_manifest.json')
    try:
        _status,_headers,body=r2._request(cfg,'GET',key=key)
        etag=str(_headers.get('ETag') or _headers.get('Etag') or '').strip()
        if etag: _REMOTE_ETAGS[prefix]=etag
        return json.loads(body.decode('utf-8'))
    except RuntimeError as e:
        if 'HTTP 404' in str(e): return None
        raise RuntimeError(f'Cloudflare manifest read failed for {key}: {e}') from e

def _download_remote(prefix:str, relative:str, target:Path)->None:
    r2,cfg=_r2_config(); key=_r2_key(prefix,relative)
    try:
        _status,_headers,body=r2._request(cfg,'GET',key=key)
    except RuntimeError as e:
        raise RuntimeError(f'Cloudflare object read failed for {key}: {e}') from e
    target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(body)

def _remote_maybe_changed(prefix:str)->bool:
    # Idle polling is one signed HEAD of the tiny authoritative manifest.  Only
    # fetch/parse the manifest when its R2 ETag changed (or after process start).
    r2,cfg=_r2_config(); key=_r2_key(prefix,'resource_manifest.json')
    try:
        _status,headers,_body=r2._request(cfg,'HEAD',key=key)
    except RuntimeError as e:
        if 'HTTP 404' in str(e): return False
        raise RuntimeError(f'Cloudflare manifest check failed for {key}: {e}') from e
    etag=str(headers.get('ETag') or headers.get('Etag') or '').strip()
    old=_REMOTE_ETAGS.get(prefix)
    if etag and old and etag==old: return False
    return True

def _remote_map(m:dict|None)->dict[str,dict]: return {str(x['path']):x for x in (m or {}).get('resources',[]) if isinstance(x,dict) and x.get('path')}

def _author()->dict[str,str]:
    # Prefer an explicit CinterForge/Steam identity when the launcher provides one;
    # otherwise use the OS account and machine name so collaborators can still
    # distinguish revisions without requiring new account infrastructure.
    name=(os.environ.get('CINTERFORGE_SYNC_AUTHOR') or os.environ.get('STEAM_PERSONA_NAME') or os.environ.get('STEAM_PERSONA') or '').strip()
    if not name:
        try: name=getpass.getuser().strip()
        except Exception: name=''
    machine=(os.environ.get('CINTERFORGE_SYNC_MACHINE') or platform.node() or '').strip()
    return {'name':name or 'Unknown collaborator','machine':machine}

def _manifest_author(m:dict|None)->dict[str,str]:
    a=(m or {}).get('author') if isinstance(m,dict) else None
    if not isinstance(a,dict): return {'name':'Another collaborator','machine':''}
    return {'name':str(a.get('name') or 'Another collaborator'),'machine':str(a.get('machine') or '')}
def _is_self_author(author:dict[str,str]|None)->bool:
    # Pulling a self-authored revision may repair local files, but it is not
    # collaborator work that the author should be asked to Review.
    remote_name=str((author or {}).get('name') or '').strip().casefold()
    local_name=str(_author().get('name') or '').strip().casefold()
    return bool(remote_name and local_name and remote_name==local_name)

def _revision(m:dict|None)->str:
    if not m:return ''
    return hashlib.sha256(json.dumps(m,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def _pull(name:str,root:Path,prefix:str)->tuple[list[str],list[str],str,dict[str,str]]:
    with _LOCK: _STATE.update(message=f'R2 · {name} · reading manifest…')
    print(f'[collaboration] R2 pull dataset={name} phase=manifest', flush=True)
    remote=_remote_manifest(prefix)
    if not remote:return [],[],'',{'name':'Another collaborator','machine':''}
    rm=_remote_map(remote); remote_revision=_revision(remote)
    previous,previous_revision=_load_previous_state(name)
    pulled=[]; conflicts=[]

    # A saved collaboration base is the proof of what was last synchronized.
    # Do not re-hash the entire asset library on every editor launch: these trees
    # contain tens of thousands of large, user-curated resources.  For unchanged
    # remote rows, existence is sufficient.  Hash only paths whose authoritative
    # remote digest changed, plus the one-time no-base bootstrap case.
    same_revision=bool(previous and previous_revision and previous_revision==remote_revision)
    with _LOCK: _STATE.update(message=f'R2 · {name} · checking {len(rm)} managed resources…')
    print(f'[collaboration] R2 pull dataset={name} phase=local-check remote_files={len(rm)} base={"current" if same_revision else ("changed" if previous else "missing")}', flush=True)

    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.cf-collab-pull-', dir=str(root)) as td:
        stage=Path(td)
        for index,(rel,row) in enumerate(rm.items(),1):
            if index == 1 or index % 250 == 0:
                with _LOCK: _STATE.update(message=f'R2 · {name} · checking {index}/{len(rm)} resources…')
            r=str(row.get('sha256') or '')
            b=previous.get(rel)
            target=_ifstarter_local_path(rel) if name=='ifstarter' else root/_safe(rel)

            # ifstarter is synchronized authored WorldData, not an asset cache.
            # Even when the manifest revision is unchanged, hash these few small
            # files so a locally divergent assignment cannot masquerade as current.
            # This is what guarantees two collaborators opening the same project see
            # the same Cloudflare-authoritative assignments. Large/cache datasets may
            # retain the existence-only shortcut.
            if same_revision and target.is_file() and name != 'ifstarter':
                continue

            # When the remote revision changed, an unchanged authoritative row is
            # still safe to preserve without hashing. Hash only changed/new remote
            # rows (or the one-time no-base bootstrap) before deciding to download.
            if b==r and target.is_file() and name != 'ifstarter':
                continue

            l=None
            if target.is_file():
                # On first bootstrap we must establish truth. On a changed remote row
                # we inspect only that path, not the whole dataset.
                l=_sha(target)
                if l==r:
                    continue

            if l is not None and b is not None and l!=b and r!=b:
                with _LOCK:
                    dirty_now=name in _DIRTY_DATASETS
                    dirty_scope=_DIRTY_PATHS.get(name)
                    locally_pending=dirty_now and (dirty_scope is None or rel in dirty_scope)
                if locally_pending:
                    conflicts.append(rel); continue
                print(f'[collaboration] replacing stale local dataset={name} path={rel!r} with newer remote revision', flush=True)
            elif b is None and l is not None:
                print(f'[collaboration] adopting remote baseline dataset={name} path={rel!r}', flush=True)

            obj=str(row.get('object') or '')
            if not obj: continue
            tmp=stage/r; tmp.parent.mkdir(parents=True,exist_ok=True)
            with _LOCK: _STATE.update(message=f'R2 · {name} · downloading {rel} ({index}/{len(rm)})…')
            print(f'[collaboration] R2 pull dataset={name} phase=download file={index}/{len(rm)} path={rel!r}', flush=True)
            _download_remote(prefix,obj,tmp)
            if _sha(tmp)!=r: raise RuntimeError(f'hash mismatch: {name}/{rel}')
            target.parent.mkdir(parents=True,exist_ok=True)
            os.replace(tmp,target)
            pulled.append(rel)

        # Remote deletion only removes a file that still matches the prior sync base.
        for rel,b in previous.items():
            if rel in rm: continue
            target=_ifstarter_local_path(rel) if name=='ifstarter' else root/_safe(rel)
            if not target.is_file(): continue
            l=_sha(target)
            if l==b:
                target.unlink()
                pulled.append(rel)
            else:
                conflicts.append(rel)

    next_base=dict(previous)
    for rel,row in rm.items():
        if rel not in conflicts: next_base[rel]=str(row.get('sha256') or '')
    for rel in list(next_base):
        if rel not in rm and rel not in conflicts: next_base.pop(rel,None)
    _save_previous(name,next_base,remote_revision)
    print(f'[collaboration] R2 pull dataset={name} phase=complete received={len(pulled)} conflicts={len(conflicts)}', flush=True)
    return pulled,conflicts,remote_revision,_manifest_author(remote)

def _build(name:str,root:Path)->tuple[Path,dict]:
    out=_tool_dir(name)
    resources=[]
    for rel,p in _files(root):
        d=_sha(p)
        staged=out/_safe(rel)
        staged.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(p,staged)
        resources.append({'path':rel,'sha256':d,'size':p.stat().st_size,'object':rel})
    payload={'schema':('cinterforge.if.world-data.resources.v2' if name=='ifstarter' else SCHEMA),'version':2,'author':_author(),'committed_at':time.time(),'resources':resources}
    (out/'resource_manifest.json').write_text(json.dumps(payload,indent=2,sort_keys=True)+'\n')
    return out,payload

def _cloudflare_upload_delta(local:Path,prefix:str,manifest:dict,outgoing:list[str])->None:
    """Publish changed WorldData files at their final story-owned R2 paths.

    The old collaboration store hid bytes behind objects/<sha>.  WorldData now
    lives directly at interactive-fiction/games/<STORY-ID>/WorldData/<file>.
    The manifest remains a small synchronization index and is committed last.
    """
    r2,cfg=_r2_config()
    rows={str(row.get('path') or ''):row for row in manifest.get('resources',[]) if isinstance(row,dict)}
    uploaded=0
    for rel in outgoing:
        row=rows.get(rel)
        if not row: raise RuntimeError(f'collaboration manifest missing outgoing resource: {rel}')
        source=local/_safe(rel)
        if not source.is_file(): raise RuntimeError(f'collaboration staged file missing: {source}')
        r2._put_file(cfg,_r2_key(prefix,rel),source)
        uploaded+=1
    manifest_path=local/'resource_manifest.json'
    if not manifest_path.is_file(): raise RuntimeError(f'collaboration manifest missing: {manifest_path}')
    r2._put_file(cfg,_r2_key(prefix,'resource_manifest.json'),manifest_path)
    print(f'[collaboration] R2 commit dataset-prefix={prefix} changed_files={len(outgoing)} uploaded_files={uploaded}',flush=True)

def _dataset():
    # Collaboration synchronizes authored project/world data only. Shared Assets
    # are stable Cloudflare resources referenced by logical/URL identity and are
    # never mirrored as part of collaboration. A local Assets tree is optional.
    return [
      ('ifstarter',_starter(),'interactive-fiction/games'),
    ]

def _live_receive_dataset():
    # Live receive follows the same world-data-only contract. Asset bytes are not
    # collaboration state and are fetched by runtime/authoring features only when
    # those bytes are actually needed.
    return _dataset()


def mark_dirty(dataset:str, paths:list[str]|None=None)->dict[str,Any]:
    """Mark a semantic dataset dirty after an authoritative save succeeds.

    paths are dataset-relative authoritative files.  Supplying them keeps a small
    world edit from publishing unrelated cache/staging differences.
    """
    global _DIRTY_AT
    name=str(dataset or '').strip().casefold()
    valid={row[0] for row in _dataset()}
    if name not in valid:
        raise ValueError(f'Unknown collaboration dataset: {dataset}')
    with _LOCK:
        _DIRTY_DATASETS.add(name)
        if paths:
            clean={PurePosixPath(str(p)).as_posix().lstrip('/') for p in paths if str(p).strip()}
            existing=_DIRTY_PATHS.get(name)
            if existing is not None:
                _DIRTY_PATHS[name]=set(existing)|clean
            elif name not in _DIRTY_PATHS:
                _DIRTY_PATHS[name]=clean
        else:
            _DIRTY_PATHS[name]=None
        # Start the debounce window on the first committed change. Do not keep
        # postponing it because unrelated cache/staging files continue changing.
        if not _DIRTY_AT:
            _DIRTY_AT=time.time()
        _STATE.update(pending=True,message=f'{name} changes pending sync\u2026')
    start()
    return status()

def _sync_now_unlocked(*,push:bool=True,force_pull:bool=False,assets_only:bool=False,pull_before_push:bool=True)->dict[str,Any]:
    """Synchronize authored Starter Pack / WorldData only.

    ``assets_only`` is retained as a compatibility argument for older callers,
    but no Assets transport is performed. Shared Assets are external Cloudflare
    resources; the local Assets directory is an optional cache/workspace.
    """
    changes=[]; conflicts=[]
    with _LOCK:
        _STATE.update(state='running',message='R2 · world data · checking…',error='')
        dirty=set(_DIRTY_DATASETS)
        dirty_paths={k:(None if v is None else set(v)) for k,v in _DIRTY_PATHS.items()}
    try:
        for name,root,prefix in _dataset():
            if not root.is_dir():
                continue
            # An explicit Project Push is authoritative local -> R2.  Its caller
            # disables pull_before_push so remote WorldData can never overwrite the
            # just-saved local tree before we build and publish it.  Background
            # collaboration sync keeps the historical reconcile-first behavior.
            should_pull = force_pull or (pull_before_push and _remote_maybe_changed(prefix))
            if should_pull:
                pulled,cf,_,author=_pull(name,root,prefix)
                if pulled:
                    if _is_self_author(author):
                        print(f"[collaboration] applied self-authored dataset={name} files={len(pulled)} author={author.get('name','Another collaborator')!r} review=skipped", flush=True)
                    else:
                        changes += [{'direction':'incoming','dataset':name,'path':p,'author':author.get('name','Another collaborator'),'machine':author.get('machine','')} for p in pulled]
                conflicts += [f'{name}:{p}' for p in cf]
            if push and name in dirty:
                out,local_manifest=_build(name,root)
                local_rows={str(r['path']):r for r in local_manifest['resources']}
                scope=dirty_paths.get(name)
                if scope is None:
                    manifest=local_manifest
                else:
                    remote=_remote_manifest(prefix) or {'resources':[]}
                    merged={str(r['path']):dict(r) for r in remote.get('resources',[]) if isinstance(r,dict) and r.get('path')}
                    for rel in scope:
                        row=local_rows.get(rel)
                        if row is None: merged.pop(rel,None)
                        else: merged[rel]=row
                    manifest=dict(local_manifest)
                    manifest['resources']=[merged[k] for k in sorted(merged,key=str.casefold)]
                    (out/'resource_manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
                current={str(r['path']):str(r['sha256']) for r in manifest['resources']}
                prior=_load_previous(name)
                candidates=set(current) if scope is None else set(scope)
                outgoing=[p for p in sorted(candidates,key=str.casefold) if p in current and prior.get(p)!=current[p]]
                if outgoing or scope is not None:
                    _cloudflare_upload_delta(out,prefix,manifest,outgoing)
                    changes += [{'direction':'outgoing','dataset':name,'path':p} for p in outgoing]
                _save_previous(name,current,_revision(manifest))
                with _LOCK:
                    _DIRTY_DATASETS.discard(name); _DIRTY_PATHS.pop(name,None)

        assets_view=os.environ.get('CINTERFORGE_IF_CODE_ASSETS_VIEW','').strip()
        active_alias=os.environ.get('CINTERFORGE_IF_STORY_ALIAS','').strip()
        if assets_view and active_alias:
            from cinter.ifserver.engine.ifplayer import _refresh_code_project_assets_view
            _refresh_code_project_assets_view(_repo(),active_alias,Path(assets_view))
        with _LOCK:
            _STATE.update(state='complete',message='World data synchronized.' if not changes else f"World sync complete · {sum(c['direction']=='incoming' for c in changes)} received · {sum(c['direction']=='outgoing' for c in changes)} sent",last_sync=time.time(),pending=bool(_DIRTY_DATASETS),changes=changes[-100:],conflicts=conflicts,error='')
    except Exception as e:
        with _LOCK:_STATE.update(state='failed',message=f'Sync failed: {e}',error=str(e),approval_required=[])
    return status()

def approve_asset_conflicts(paths:list[str])->dict[str,Any]:
    clean={PurePosixPath(str(p)).as_posix().lstrip('/') for p in paths if str(p).strip()}
    with _LOCK:
        pending=set(_STATE.get('approval_required') or [])
    if not clean or not clean.issubset(pending):
        raise ValueError(f'Asset conflict approval must match pending paths: {sorted(pending)}')
    _APPROVED_ASSET_CONFLICTS.update(clean)
    print(f'[collaboration] asset conflict approval one-shot paths={sorted(clean)}',flush=True)
    return sync_now(push=False,force_pull=False)

def sync_now(*,push:bool=True,force_pull:bool=False,assets_only:bool=False,pull_before_push:bool=True)->dict[str,Any]:
    # Serialize explicit saves, passive pulls, and startup pulls.  Previously
    # overlapping workers could publish/pull the same revision several times.
    with _SYNC_RUN_LOCK:
        return _sync_now_unlocked(push=push,force_pull=force_pull,assets_only=assets_only,pull_before_push=pull_before_push)


def _complete_initial_pull()->dict[str,Any]:
    """Force the one launch pull without publishing local state."""
    global _INITIAL_PULL_DONE
    if _INITIAL_PULL_DONE:
        return status()
    with _INITIAL_PULL_LOCK:
        if _INITIAL_PULL_DONE:
            return status()
        print('[collaboration] receiver initial pull start', flush=True)
        result=sync_now(push=False,force_pull=False)
        if result.get('state') == 'failed':
            print(f"[collaboration] ERROR receiver initial pull: {result.get('error') or result.get('message') or 'unknown error'}", flush=True)
            return result
        # Initial collaboration pull ends here. Provenance harvesting is a
        # project-open operation, deliberately separated from process launch.
        # The browser invokes it only after this pull has completed and the
        # synchronized WorldData has been persisted locally.
        _INITIAL_PULL_DONE=True
        incoming=sum(1 for row in (result.get('changes') or []) if row.get('direction')=='incoming')
        print(f'[collaboration] receiver initial pull complete files={incoming}', flush=True)
        return result

def ensure_receiver_started()->dict[str,Any]:
    """Start collaboration and complete one pull before live assignment reads."""
    start()
    return _complete_initial_pull()

def status()->dict[str,Any]:
    with _LOCK:return dict(_STATE)

def _watch_snapshot()->dict[str,dict[str,tuple[int,int]]]:
    out={}
    for name,root,_ in _dataset():
        if root.is_dir():out[name]={rel:(p.stat().st_mtime_ns,p.stat().st_size) for rel,p in _files(root)}
    return out

def _remote_changed()->list[dict]:
    notes=[]
    for name,root,prefix in _live_receive_dataset():
        if not _remote_maybe_changed(prefix): continue
        remote=_remote_manifest(prefix)
        if not remote:continue
        rev=_revision(remote)
        try: old=json.loads(_manifest_path(name).read_text()).get('remote_revision','')
        except Exception: old=''
        if old and rev!=old:
            author=_manifest_author(remote)
            if _is_self_author(author):
                continue
            rm=_remote_map(remote); basefiles=_load_previous(name)
            for rel,row in rm.items():
                if basefiles.get(rel)!=str(row.get('sha256') or ''):
                    notes.append({'direction':'available','dataset':name,'path':rel,'author':author.get('name','Another collaborator'),'machine':author.get('machine','')})
    return notes

def _loop():
    global _DIRTY_AT
    # Launch is local-authoring only. Never pull remote WorldData implicitly here;
    # Cloudflare -> local reconciliation belongs to the explicit Pull/Sync action.
    snap=_watch_snapshot(); changed_at=0.0; last_remote=time.time()
    while not _STOP.wait(2.0):
        try:
            now=time.time(); new=_watch_snapshot()
            if new!=snap:
                # Filesystem activity is not a collaboration commit. IFPlayer stages
                # thumbnails/caches under these trees, so treating every write as an
                # upload dirtied dozens of unrelated resources. Semantic save actions
                # call mark_dirty() explicitly; the watcher only refreshes its snapshot.
                snap=new
            dirty_at=_DIRTY_AT
            if (changed_at and now-changed_at>=_DEBOUNCE) or (dirty_at and now-dirty_at>=_DEBOUNCE):
                sync_now(push=True);snap=_watch_snapshot();changed_at=0.0;_DIRTY_AT=0.0;last_remote=now
            elif now-last_remote>=_REMOTE_INTERVAL:
                # Do not inspect or pull remote WorldData in the background. The
                # local authoring tree remains authoritative until an explicit
                # Pull/Sync operation requests Cloudflare reconciliation.
                last_remote=now
                with _LOCK:_STATE['last_remote_check']=now
        except Exception as e:
            print(f'[collaboration] ERROR automatic sync: {e}',flush=True)
            with _LOCK:_STATE.update(state='failed',error=str(e),message=f'Sync watch error: {e}')

def launch_full_pull_async()->dict[str,Any]:
    """Start collaboration services without mutating local authoring state.

    Kept as a compatibility entry point for the host. Launch must never perform
    Cloudflare -> local reconciliation; explicit Pull/Sync owns that operation.
    """
    return start()


def start()->dict[str,Any]:
    global _THREAD
    with _LOCK:
        # sync-start is the launch capability handshake. It must acknowledge
        # immediately even when automatic sync is already running. Calling
        # status() while holding _LOCK deadlocks because status() takes the same
        # non-reentrant lock; that made a repeated sync-start hang until the
        # browser timed out (and made Assets appear to be what finally unlocked
        # the application). Return the current state directly under this lock.
        if _THREAD and _THREAD.is_alive():
            return dict(_STATE)
        _STOP.clear()
        # Publish the launch-pull state before the worker is visible to browser
        # polling.  Without this, sync-status can observe the old 'idle' state in
        # the small window between Thread.start() and _sync_now_unlocked(), causing
        # Assets/Build to be declared ready before the forced pull/reconcile runs.
        _STATE.update(state='idle',message='Local authoring state ready.',error='')
        _THREAD=threading.Thread(target=_loop,name='cinterforge-collaboration-sync',daemon=True)
        _THREAD.start()
        return dict(_STATE)
