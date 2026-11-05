#!/usr/bin/env python3
"""Build deterministic, checked-in client-library artifacts for large web tools.

Maintainer source/build trees stay under Builds.  The durable repository boundary
is CinterForgeWebApp/static/Code/Libs/CinterForgeVendor: compressed, versioned
browser-runtime libraries plus a hash manifest.  Consumers expand these archives
back into Builds/InteractiveFiction/<Tool>/Web without Git/npm/Node.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Import the canonical external Builds resolver from the CinterForge server.
_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cinter.io.CinterFileIO import cinterforgeBuildsRootPath

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import hashlib, json, shutil, zipfile
from pathlib import Path, PurePosixPath

SCHEMA = "cinterforge.client-vendor.v1"
TOOLS = {
    "Blockbench": ("blockbench.json", ("index.html", "dist/bundle.js")),
    "CodeOSS": ("codeoss.json", ("out/vs/code/browser/workbench/workbench.html", "product.json")),
}
EXCLUDED_NAMES = {".DS_Store"}
EXCLUDED_SUFFIXES = {".map"}

def _sha(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024), b''): h.update(b)
    return h.hexdigest()

def vendor_root(repo: Path) -> Path:
    return repo / "CinterForgeWebApp/static/Code/Libs/CinterForgeVendor"

def _keep(path: Path) -> bool:
    return path.name not in EXCLUDED_NAMES and path.suffix.lower() not in EXCLUDED_SUFFIXES and not path.name.startswith('._')

def build_tool(repo: Path, tool: str) -> dict:
    manifest_name, required = TOOLS[tool]
    src_root=cinterforgeBuildsRootPath(repo) / "InteractiveFiction" / tool
    web=src_root / "Web"
    missing=[r for r in required if not (web/r).is_file()]
    if not (src_root/manifest_name).is_file(): missing.append(manifest_name)
    if missing: raise RuntimeError(f"{tool} finished runtime incomplete: {', '.join(missing)}")
    upstream=json.loads((src_root/manifest_name).read_text(encoding='utf-8'))
    out=vendor_root(repo); out.mkdir(parents=True, exist_ok=True)
    archive=out/f"{tool}.cflib"
    tmp=archive.with_suffix('.cflib.tmp'); tmp.unlink(missing_ok=True)
    files=[]
    with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        info=zipfile.ZipInfo('.cinterforge-manifest.json'); info.date_time=(2026,1,1,0,0,0); info.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(info, (src_root/manifest_name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        for p in sorted(web.rglob('*'), key=lambda p:p.relative_to(web).as_posix().casefold()):
            if not p.is_file() or not _keep(p): continue
            rel=p.relative_to(web).as_posix(); files.append((rel,p.stat().st_size))
            info=zipfile.ZipInfo(rel); info.date_time=(2026,1,1,0,0,0); info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,p.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    tmp.replace(archive)
    return {"tool":tool,"archive":archive.name,"sha256":_sha(archive),"archive_bytes":archive.stat().st_size,
            "unpacked_bytes":sum(n for _,n in files),"files":len(files),"upstream":{k:upstream.get(k) for k in ('repository','ref','commit','version','schema')}}

def _write_requirements(repo: Path, root: Path, records: list[dict]) -> Path:
    """Write the complete durable client-library pin ledger.

    This is a human-readable Markdown review surface for every frontend library
    under static/Code/Libs. It is not a pip input.
    Exact upstream versions are used where machine-readable metadata exists;
    legacy manually-maintained libraries without version metadata are pinned by
    content SHA-256 rather than having a version invented for them.
    """
    libs = repo / 'CinterForgeWebApp/static/Code/Libs'
    rows = []
    def add_row(component, version, source, sha256, bytes_value=''):
        rows.append((str(component), str(version), str(source), str(sha256), str(bytes_value or '')))

    # Large vendored browser products use their authoritative upstream metadata.
    for rec in sorted(records, key=lambda x: str(x.get('tool','')).casefold()):
        up = rec.get('upstream') or {}
        version = up.get('version') or up.get('commit') or up.get('ref') or ('sha256:' + str(rec['sha256']))
        source = up.get('repository') or f"CinterForgeVendor/{rec['archive']}"
        add_row(rec['tool'], version, source, rec['sha256'], rec.get('archive_bytes',''))

    # Exact pinned IFPlayer Babylon producer.
    bmanifest = repo/'CinterForgeWebApp/static/Code/Libs/Babylon'/ '9.26.1' / 'manifest.json'
    if bmanifest.is_file():
        b = json.loads(bmanifest.read_text(encoding='utf-8'))
        for f in sorted(b.get('files',[]), key=lambda x:x.get('file','').casefold()):
            add_row(f"Babylon/{f['file']}", b['babylon_version'], f['url'], f['sha256'], f.get('bytes',''))

    # Package-authored semantic pins for checked-in frontend packages.
    exact_component_prefixes=set()
    for component in ("Graphviz", "ZMachine"):
        package_path=libs/component/"package.json"
        if not package_path.is_file():
            continue
        try: package=json.loads(package_path.read_text(encoding="utf-8"))
        except Exception: continue
        version=str(package.get("version") or "").strip()
        repository=package.get("repository")
        if isinstance(repository,dict): repository=repository.get("url")
        source=str(repository or package.get("homepage") or f"CinterForgeWebApp/static/Code/Libs/{component}")
        if version:
            files=[p for p in (libs/component).rglob("*") if p.is_file() and _keep(p)]
            h=hashlib.sha256(); total=0
            for f in sorted(files,key=lambda p:p.relative_to(libs/component).as_posix().casefold()):
                h.update(f.relative_to(libs/component).as_posix().encode()+b"\0"+_sha(f).encode()+b"\n"); total+=f.stat().st_size
            add_row(component, version, source, h.hexdigest(), total)
            exact_component_prefixes.add(component)

    # Every remaining authoritative library is pinned from static/Code/Libs.
    # Runtime/Libs is generated from this tree and must never become a second
    # dependency authority.  Pin individual files so every shipped runtime byte
    # (including Havok/PEP/Vue/LilGUI/MSDF assets) remains reviewable.
    for child in sorted(libs.iterdir(), key=lambda p:p.name.casefold()) if libs.is_dir() else []:
        if child.name in {'CinterForgeVendor','Legal','REQUIREMENTS.md','external_frontend_manifest.json'} | exact_component_prefixes:
            continue
        files = [p for p in child.rglob('*') if p.is_file() and _keep(p)] if child.is_dir() else ([child] if child.is_file() and _keep(child) else [])
        for f in sorted(files, key=lambda p:p.relative_to(libs).as_posix().casefold()):
            rel=f.relative_to(libs).as_posix()
            add_row(child.name, 'content pin', f'CinterForgeWebApp/static/Code/Libs/{rel}', _sha(f), f.stat().st_size)
    lines = [
        '# CinterForge Frontend Library Requirements',
        '',
        'Generated from the frontend library inventory. Do not hand-edit.',
        '',
        '| Component | Version / pin | Source | Size | SHA-256 |',
        '| --- | --- | --- | ---: | --- |',
    ]
    for component, version, source, digest, size in sorted(rows, key=lambda r: r[0].casefold()):
        source = source.replace('|', r'\|')
        lines.append(f'| {component} | {version} | {source} | {size} | `{digest}` |')
    lines += ['', 'A **content pin** means no trustworthy semantic version is currently recorded; the exact shipped bytes are pinned by SHA-256.']
    out = libs/'REQUIREMENTS.md'
    out.write_text('\n'.join(lines)+'\n', encoding='utf-8')
    old = root/'requirements.txt'
    old.unlink(missing_ok=True)
    return out

def refresh_requirements(repo: Path) -> Path:
    repo=Path(repo).resolve(); root=vendor_root(repo); manifest=root/'vendor_manifest.json'
    records=[]
    if manifest.is_file():
        try: records=list((json.loads(manifest.read_text(encoding='utf-8')) or {}).get('tools') or [])
        except Exception: records=[]
    return _write_requirements(repo,root,records)

def build_all(repo: Path, *, require_all=True) -> dict:
    repo=repo.resolve(); records=[]
    for tool in TOOLS:
        try: records.append(build_tool(repo,tool))
        except RuntimeError:
            if require_all: raise
    root=vendor_root(repo)
    # Inventory manually managed client-side libraries too. This makes drift visible
    # before we migrate them package-by-package to pinned producer recipes.
    inventory=[]
    libs=repo/'CinterForgeWebApp/static/Code/Libs'
    for p in sorted(libs.rglob('*')):
        if p.is_file() and 'CinterForgeVendor' not in p.parts and _keep(p):
            inventory.append({"path":p.relative_to(repo).as_posix(),"bytes":p.stat().st_size,"sha256":_sha(p)})
    # Audit every frontend source for external JavaScript URLs. Exact @version URLs
    # are reproducible pins; unversioned CDN URLs remain visible as migration debt.
    import re
    external=[]
    scan_roots=[repo/'CinterForgeWebApp', repo/'CinterForgeServer/cinter/ifplayer']
    seen=set()
    for sr in scan_roots:
        if not sr.is_dir(): continue
        for p in sr.rglob('*'):
            if not p.is_file() or p.suffix.lower() not in {'.html','.js','.toml','.md'}: continue
            if 'node_modules' in p.parts or 'Builds' in p.parts: continue
            try: text=p.read_text(encoding='utf-8')
            except (UnicodeDecodeError,OSError): continue
            for url in re.findall(r'https?://[^\"\'<>\s)]+', text):
                if not (url.endswith('.js') or '.js?' in url or 'cdn.' in url or 'jsdelivr.net/npm/' in url): continue
                key=(p.relative_to(repo).as_posix(),url)
                if key in seen: continue
                seen.add(key); external.append({'source':key[0],'url':url,'pinned':bool(re.search(r'@\d+(?:\.\d+){1,2}(?:/|$)',url))})
    local_runtime=[]
    owb=repo/'CinterForgeWebApp/static/Code/Libs'
    if owb.is_dir():
        for p in sorted(owb.rglob('*')):
            if p.is_file() and _keep(p): local_runtime.append({'path':p.relative_to(repo).as_posix(),'bytes':p.stat().st_size,'sha256':_sha(p)})
    payload={"schema":SCHEMA,"tools":records,"managed_library_inventory":inventory,
             "ifplayer_local_runtime_libraries":local_runtime,"external_script_urls":external}
    (root/'vendor_manifest.json').write_text(json.dumps(payload,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    _write_requirements(repo, root, records)
    return payload

def install_tool(repo: Path, tool: str) -> Path:
    archive=vendor_root(repo)/f"{tool}.cflib"
    if not archive.is_file(): raise RuntimeError(f"vendored {tool} library missing: {archive}")
    dest=cinterforgeBuildsRootPath(repo)/'InteractiveFiction'/tool/'Web'; stage=dest.with_name('Web.vendor-staging')
    shutil.rmtree(stage,ignore_errors=True); stage.mkdir(parents=True)
    root=stage.resolve()
    with zipfile.ZipFile(archive) as z:
        for i in z.infolist():
            target=(stage/Path(*PurePosixPath(i.filename).parts)).resolve()
            if target != root and root not in target.parents: raise RuntimeError(f"unsafe vendor path {i.filename}")
            if i.is_dir(): target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(i) as s,target.open('wb') as d: shutil.copyfileobj(s,d)
    embedded=stage/'.cinterforge-manifest.json'
    manifest_name=TOOLS[tool][0]
    if not embedded.is_file(): raise RuntimeError(f'vendored {tool} library has no embedded manifest')
    manifest_bytes=embedded.read_bytes(); embedded.unlink()
    shutil.rmtree(dest,ignore_errors=True); stage.replace(dest)
    root=cinterforgeBuildsRootPath(repo)/'InteractiveFiction'/tool; root.mkdir(parents=True,exist_ok=True); (root/manifest_name).write_bytes(manifest_bytes)
    return dest

if __name__=='__main__':
    import argparse
    ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--install',choices=tuple(TOOLS))
    a=ap.parse_args(); print(json.dumps({"installed":str(install_tool(a.repo_root.resolve(),a.install))} if a.install else build_all(a.repo_root.resolve()),indent=2))
