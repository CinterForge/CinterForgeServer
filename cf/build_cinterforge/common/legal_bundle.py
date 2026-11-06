#!/usr/bin/env python3
"""Generate the human-reviewable third-party legal bundle for IF/client inputs."""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import hashlib, json, re, shutil
# The legal scanner reads generated vendor products from the external Builds root.
_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cf.io.CinterIO import cinterforgeBuildsRootPath


def _source_relative(path: Path, repo: Path) -> Path:
    """Provide stable manifest names for files outside the source checkout."""
    path = path.resolve()
    builds = cinterforgeBuildsRootPath(repo)
    if path.is_relative_to(builds):
        return Path("Builds") / path.relative_to(builds)
    return path.relative_to(repo)

from pathlib import Path

SCHEMA='cinterforge.legal.v3'
LEGAL_NAMES=re.compile(r'^(license|licence|copying|notice|eula|copyright|third[-_ ]?party(?:notices?)?)(\.|$)',re.I)
SKIP_PARTS={'.git','__pycache__','CinterForgePreflight','Legal'}
LICENSE_TITLES={
 'MIT':'MIT License','Apache-2.0':'Apache License 2.0','BSD':'BSD License','ISC':'ISC License',
 'AGPL':'GNU Affero General Public License','GPL':'GNU General Public License',
 'LGPL':'GNU Lesser General Public License','MPL':'Mozilla Public License','EPL':'Eclipse Public License',
 'Creative-Commons':'Creative Commons License','EULA-Custom':'End User License Agreement',
 'Custom-Other':'Custom / Other Legal Terms','Third-Party-Notices':'Third-Party Notices',
}

def _classify(text:str,name:str='')->str:
 t=text.lower(); n=name.lower()
 if 'third' in n and ('party' in n or 'parties' in n): return 'Third-Party-Notices'
 if 'gnu affero general public license' in t: return 'AGPL'
 if 'gnu lesser general public license' in t: return 'LGPL'
 if 'gnu general public license' in t: return 'GPL'
 if 'apache license' in t and 'version 2' in t: return 'Apache-2.0'
 if 'mozilla public license' in t: return 'MPL'
 if 'eclipse public license' in t: return 'EPL'
 if 'redistribution and use in source and binary forms' in t and 'neither the name' in t: return 'BSD'
 if 'permission is hereby granted, free of charge' in t: return 'MIT'
 if 'isc license' in t or ('permission to use, copy, modify, and/or distribute' in t and 'the software is provided "as is"' in t): return 'ISC'
 if 'creative commons' in t: return 'Creative-Commons'
 if 'end user license agreement' in t or 'eula' in n: return 'EULA-Custom'
 return 'Custom-Other'

def _json(path:Path):
 try: return json.loads(path.read_text(encoding='utf-8'))
 except Exception: return None

def _repo_url(v):
 if isinstance(v,dict): v=v.get('url')
 if not isinstance(v,str): return None
 if v.startswith('git+'): v=v[4:]
 if v.endswith('.git'): v=v[:-4]
 return v if v.startswith(('http://','https://')) else None

def _component(path:Path, repo:Path)->dict:
 """Use authoritative nearby metadata; fall back to a stable directory name, never a prettified guess."""
 stop = cinterforgeBuildsRootPath(repo) if path.is_relative_to(cinterforgeBuildsRootPath(repo)) else repo.resolve()
 for d in [path.parent,*path.parents]:
  if d==stop.parent: break
  pj=d/'package.json'
  if pj.is_file():
   o=_json(pj) or {}; name=o.get('displayName') or o.get('name')
   if isinstance(name,str) and name:
    return {'name':name,'version':o.get('version'),'license_declared':o.get('license'),
            'upstream':_repo_url(o.get('repository')) or _repo_url(o.get('homepage')),
            'metadata':_source_relative(pj, repo).as_posix()}
  for mf in ('blockbench.json','codeoss.json','collaboration.json'):
   q=d/mf
   if q.is_file():
    o=_json(q) or {}; fallback={'blockbench.json':'Blockbench','codeoss.json':'Code-OSS','collaboration.json':'CinterForge Collaboration Server'}[mf]
    return {'name':o.get('name') or o.get('tool') or fallback,'version':o.get('version') or o.get('ref') or o.get('commit'),
            'license_declared':o.get('license'),'upstream':_repo_url(o.get('repository')) or _repo_url(o.get('source_url')),
            'metadata':_source_relative(q, repo).as_posix()}
 # Known generated product roots provide identity even when their manifest is a sibling of Web.
 parts=_source_relative(path, repo).parts
 if len(parts)>=3 and parts[:2]==('Builds','InteractiveFiction'):
  return {'name':parts[2],'version':None,'license_declared':None,'upstream':None,'metadata':None}
 return {'name':path.parent.name or 'Unknown component','version':None,'license_declared':None,'upstream':None,'metadata':None}

def _safe(s:str)->str:
 s=re.sub(r'[\\/:*?"<>|]+','-',s).strip(' .')
 s=re.sub(r'\s+',' ',s)
 return s[:100] or 'Unknown component'

def _ext(path:Path)->str:
 return path.suffix if path.suffix.lower() in {'.md','.markdown','.txt','.html','.htm'} else '.txt'

def _document_label(path:Path, kind:str)->str:
 # Human disambiguator only. Never expose content hashes in review filenames.
 stem=re.sub(r'[-_]+',' ',path.stem).strip()
 if re.fullmatch(r'(license|licence|copying|copyright)',stem,re.I): return LICENSE_TITLES[kind]
 if re.search(r'third[ -]?party',stem,re.I): return 'Third-Party Notices'
 if re.fullmatch(r'notice',stem,re.I): return 'Notice'
 if re.fullmatch(r'eula',stem,re.I): return 'EULA'
 return stem or LICENSE_TITLES[kind]

def collect(repo:Path)->dict:
 repo=repo.resolve()
 # Legal is a generated Builds resource, not WebApp authored source.
 # Isolate this producer so regeneration cannot erase the user's other
 # root-level Legal documents or the independent Universes tree.
 out=cinterforgeBuildsRootPath(repo)/'Legal/Generated/InteractiveFiction' 
 shutil.rmtree(out,ignore_errors=True); out.mkdir(parents=True)
 roots=[cinterforgeBuildsRootPath(repo)/'InteractiveFiction',repo/'CinterForgeServer/cf/ifplayer']
 records={}
 for root in roots:
  if not root.is_dir(): continue
  for p in root.rglob('*'):
   if not p.is_file() or any(part in SKIP_PARTS for part in p.parts) or not LEGAL_NAMES.match(p.name): continue
   try: data=p.read_bytes(); text=data.decode('utf-8',errors='replace')
   except OSError: continue
   digest=hashlib.sha256(data).hexdigest(); comp=_component(p,repo); kind=_classify(text,p.name)
   key=(digest,comp['name'],kind); source=_source_relative(p, repo).as_posix()
   if key in records:
    records[key]['sources'].append(source); continue
   title=LICENSE_TITLES[kind]
   base=f"{_safe(comp['name'])} — {_safe(title)}"
   dst=out/kind/(base+_ext(p)); dst.parent.mkdir(parents=True,exist_ok=True)
   if dst.exists() and hashlib.sha256(dst.read_bytes()).hexdigest()!=digest:
    # Multiple legal documents for one component keep readable source-derived
    # titles. Numeric suffixes are only a last-resort collision mechanism.
    label=_safe(_document_label(p,kind)); base=f"{_safe(comp['name'])} — {label}"
    dst=out/kind/(base+_ext(p)); n=2
    while dst.exists() and hashlib.sha256(dst.read_bytes()).hexdigest()!=digest:
     dst=out/kind/(f"{base} ({n})"+_ext(p)); n+=1
   dst.write_bytes(data)
   records[key]={'component':comp['name'],'version':comp['version'],'license_declared':comp['license_declared'],
     'license_type':kind,'license_title':title,'file':dst.relative_to(out).as_posix(),'sha256':digest,
     'sources':[source],'upstream':comp['upstream'],'metadata':comp['metadata']}
 found=sorted(records.values(),key=lambda x:(x['component'].lower(),x['license_type'],x['file']))
 # Major vendor metadata supplements package-local metadata without fabricating licenses.
 upstream=[]; vm=repo/'CinterForgeWebApp/static/Code/Libs/CinterForgeVendor/vendor_manifest.json'
 if vm.is_file():
  try:
   for tool in (_json(vm) or {}).get('tools',[]):
    up=tool.get('upstream') or {}; upstream.append({'component':tool.get('tool'),'repository':up.get('repository'),'ref':up.get('ref'),'commit':up.get('commit'),'version':up.get('version')})
  except Exception: pass
 manifest={'schema':SCHEMA,'documents':len(found),'licenses':found,'upstream_components':upstream}
 (out/'LEGAL_MANIFEST.json').write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n',encoding='utf-8')
 lines=['# CinterForge Interactive Fiction — Third-Party Legal Review','',
  'Human-reviewable inventory generated from legal documents actually present in CinterForge Interactive Fiction source/build inputs. License text is copied verbatim; names, versions, and upstream links come from nearby machine-readable metadata when available.','',
  f'Component/legal-document records: **{len(found)}**','',
  '## Components','',
  '| Component | Version / pin | License document | Declared license | Upstream |','|---|---|---|---|---|']
 for x in found:
  version=str(x['version'] or 'Not stated'); declared=str(x['license_declared'] or 'Not stated'); upstream=x['upstream'] or 'Not stated'
  lines.append(f"| {x['component']} | {version} | [{x['license_title']}]({x['file'].replace(' ','%20')}) | {declared} | {upstream} |")
 lines += ['','## Attention / custom terms','']
 attention=[x for x in found if x['license_type'] in {'Custom-Other','EULA-Custom','AGPL','GPL','LGPL'}]
 if not attention: lines.append('No Custom/EULA/GNU-family documents were discovered in this generated input set.')
 for x in attention: lines.append(f"- **{x['component']}** — {x['license_title']} — `{x['file']}`")
 lines += ['','## Documents by license type']
 for kind in sorted({x['license_type'] for x in found}):
  lines += ['',f"### {LICENSE_TITLES[kind]}"]
  for x in [r for r in found if r['license_type']==kind]:
   lines.append(f"- **{x['component']}** — [{x['license_title']}]({x['file'].replace(' ','%20')})")
   if x['version']: lines.append(f"  - Version/pin: `{x['version']}`")
   if x['license_declared']: lines.append(f"  - Package-declared license: `{x['license_declared']}`")
   if x['upstream']: lines.append(f"  - Upstream: {x['upstream']}")
   lines.append('  - Found at: '+', '.join(f'`{s}`' for s in x['sources']))
 lines += ['','## Review note','',
  'SHA-256 values and complete provenance remain in `LEGAL_MANIFEST.json`; hashes are intentionally not used as human-facing filenames. `Not stated` means the nearby source metadata did not provide the value; the generator does not invent it. Legal should review the Attention / custom terms section first and confirm redistribution obligations for every shipped component.']
 (out/'SUMMARY.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
 return manifest

if __name__=='__main__':
 import argparse
 ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); a=ap.parse_args(); print(json.dumps(collect(a.repo_root),indent=2))
