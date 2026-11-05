#!/usr/bin/env python3
"""Build finished CinterForge IF collaboration runtime artifacts.

Maintainer producer. Runtime/preflight receive only compiled executables and the
browser SDK/manifest/licenses; Bun and node_modules are build intermediates.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow this script to be executed directly while importing shared build_cinterforge modules.
_BUILD_CINTERFORGE_ROOT = Path(__file__).resolve().parent.parent
if str(_BUILD_CINTERFORGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_BUILD_CINTERFORGE_ROOT))
import argparse, json, os, platform, shutil, socket, subprocess, time, urllib.request

# The collaboration build products live in the sibling Builds tree.
_SERVER_ROOT = Path(__file__).resolve().parents[3]
if str(_SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(_SERVER_ROOT))
from cinter.io.CinterFileIO import cinterforgeBuildsRootPath
from pathlib import Path

COLYSEUS_VERSION="0.18.6"; BUN_WEBSOCKETS_VERSION="0.18.2"; COLYSEUS_SDK_VERSION="0.18.2"
SCHEMA="cinterforge.if.collaboration.v2"
SERVER_SOURCE=r'''import { Server, Room } from "colyseus";
import { BunWebSockets } from "@colyseus/bun-websockets";
class CinterRoom extends Room { onCreate() { this.maxClients=64; this.onMessage("cinter_action",(client,action)=>{ if(!action||action.version!==1||typeof action.scope!=="string"||typeof action.action!=="string") return; this.broadcast("cinter_action",{...action,source:client.sessionId}); }); } }
const port=Number(process.env.CINTER_COLLAB_PORT||2567); const healthPort=Number(process.env.CINTER_COLLAB_HEALTH_PORT||port+1); const gameServer=new Server({transport:new BunWebSockets({})}); gameServer.define("cinter",CinterRoom); await gameServer.listen(port); const health=Bun.serve({port:healthPort,fetch(req){const u=new URL(req.url); if(u.pathname==="/healthz") return Response.json({ok:true,service:"cinter-collab"}); return new Response("not found",{status:404});}}); let stopping=false; const shutdown=async()=>{if(stopping)return; stopping=true; health.stop(true); await gameServer.gracefullyShutdown(); process.exit(0);}; process.on("SIGTERM",shutdown); process.on("SIGINT",shutdown); console.log(`[cinter-collab] listening port=${port} health=${healthPort}`);
'''
CLIENT_SOURCE='export * from "@colyseus/sdk";\n'

def run(argv,cwd):
 print('[collaboration] run:',' '.join(map(str,argv)),flush=True); cp=subprocess.run([str(x) for x in argv],cwd=str(cwd),text=True)
 if cp.returncode: raise RuntimeError(f"collaboration build failed ({cp.returncode}): {' '.join(map(str,argv))}")

def ensure_bun():
 bun=shutil.which('bun')
 if bun: return bun
 if platform.system()=='Darwin' and shutil.which('brew'):
  run([shutil.which('brew'),'install','bun'],Path.cwd()); bun=shutil.which('bun')
 if not bun: raise RuntimeError('collaboration producer requires Bun on the maintainer host')
 return bun

def _free_port() -> int:
 with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
  sock.bind(("127.0.0.1",0)); return int(sock.getsockname()[1])

def smoke_test(exe:Path, *, timeout:float=15.0)->dict:
 """Launch a native collaboration executable, prove health response, then require graceful exit."""
 port=_free_port(); health=_free_port(); env=os.environ.copy(); env["CINTER_COLLAB_PORT"]=str(port); env["CINTER_COLLAB_HEALTH_PORT"]=str(health)
 print(f"[collaboration] smoke: launch {exe} port={port} health={health}",flush=True)
 proc=subprocess.Popen([str(exe)],cwd=str(exe.parent),env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 deadline=time.monotonic()+timeout; body=None
 try:
  while time.monotonic()<deadline:
   if proc.poll() is not None: break
   try:
    with urllib.request.urlopen(f"http://127.0.0.1:{health}/healthz",timeout=.5) as response:
     body=json.loads(response.read().decode("utf-8"))
    if body.get("ok") is True: break
   except Exception: time.sleep(.1)
  if not body or body.get("ok") is not True:
   output=proc.stdout.read() if proc.poll() is not None and proc.stdout else ""
   raise RuntimeError(f"collaboration smoke health check failed for {exe}: {output}")
  proc.terminate()
  try: rc=proc.wait(timeout=5)
  except subprocess.TimeoutExpired:
   proc.kill(); proc.wait(); raise RuntimeError(f"collaboration smoke did not shut down gracefully: {exe}")
  if rc != 0: raise RuntimeError(f"collaboration smoke exited {rc}: {exe}")
  print(f"[collaboration] smoke: PASS {exe}",flush=True); return {"ok":True,"health":body}
 finally:
  if proc.poll() is None:
   proc.kill(); proc.wait()

def _runtime_files(root:Path, exe:Path, runtime:Path):
 runtime.mkdir(parents=True,exist_ok=True)
 for old in runtime.iterdir():
  if old.is_dir(): shutil.rmtree(old)
  else: old.unlink()
 shutil.copy2(exe,runtime/exe.name); shutil.copytree(root/'browser',runtime/'browser'); shutil.copytree(root/'licenses',runtime/'licenses'); shutil.copy2(root/'collaboration.json',runtime/'collaboration.json')

def build(repo:Path, *, target:str='host', stage_runtime:bool=True)->dict:
 repo=repo.resolve(); root=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Collaboration'; source=root/'Source'; browser=root/'browser'; licenses=root/'licenses'
 source.mkdir(parents=True,exist_ok=True); browser.mkdir(parents=True,exist_ok=True); licenses.mkdir(parents=True,exist_ok=True)
 package={'private':True,'type':'module','dependencies':{'colyseus':COLYSEUS_VERSION,'@colyseus/bun-websockets':BUN_WEBSOCKETS_VERSION,'@colyseus/sdk':COLYSEUS_SDK_VERSION}}
 (source/'package.json').write_text(json.dumps(package,indent=2)+'\n'); (source/'CinterCollabServer.js').write_text(SERVER_SOURCE); (source/'client.js').write_text(CLIENT_SOURCE)
 bun=ensure_bun()
 run([bun,'install'],source)
 if target=='linux-x64': platform_dir='linux-x64'; target_arg='bun-linux-x64'; exe_name='CinterCollabServer'
 elif target=='windows-x64': platform_dir='windows-x64'; target_arg='bun-windows-x64'; exe_name='CinterCollabServer.exe'
 elif target=='host':
  platform_dir='macos-arm64' if platform.system()=='Darwin' and platform.machine()=='arm64' else ('linux-x64' if platform.system()=='Linux' else platform.system().lower())
  target_arg=None; exe_name='CinterCollabServer.exe' if os.name=='nt' else 'CinterCollabServer'
 else: raise RuntimeError(f'unsupported collaboration target: {target}')
 outdir=root/platform_dir; outdir.mkdir(parents=True,exist_ok=True); exe=outdir/exe_name
 cmd=[bun,'build','./CinterCollabServer.js','--compile']
 if target_arg: cmd.append(f'--target={target_arg}')
 cmd += ['--outfile',str(exe)]; run(cmd,source)
 native_target = target=='host' or (target=='linux-x64' and platform.system()=='Linux' and platform.machine() in ('x86_64','amd64')) or (target=='windows-x64' and platform.system()=='Windows' and platform.machine().lower() in ('amd64','x86_64'))
 smoke = smoke_test(exe) if native_target else None
 run([bun,'build','./client.js','--target','browser','--minify','--outfile',str(browser/'colyseus.js')],source)
 for pkg in ('colyseus','@colyseus/bun-websockets','@colyseus/sdk'):
  lic=source/'node_modules'/pkg/'LICENSE'
  if not lic.is_file(): raise RuntimeError(f'missing collaboration dependency license: {lic}')
  (licenses/(pkg.replace('/','_')+'.LICENSE')).write_bytes(lic.read_bytes())
 manifest_path=root/'collaboration.json'; manifest={'schema':SCHEMA,'browser':'browser/colyseus.js','packages':package['dependencies'],'targets':{},'smoke_tests':{}}
 if manifest_path.is_file():
  try:
   prior=json.loads(manifest_path.read_text()); manifest['targets'].update(prior.get('targets') or {}); manifest['smoke_tests'].update(prior.get('smoke_tests') or {})
  except Exception: pass
 manifest['targets'][platform_dir]=f'{platform_dir}/{exe.name}'; manifest['target']=platform_dir; manifest['server']=f'{platform_dir}/{exe.name}'
 manifest['smoke_tests'][platform_dir] = ({'status':'passed','health':smoke['health'],'graceful_shutdown':True} if smoke else {'status':'pending-native-execution','reason':'cross-compiled target cannot execute on producer host'})
 manifest_path.write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
 if stage_runtime and target=='host': _runtime_files(root,exe,cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Runtime/Collaboration')
 return manifest

def build_all(repo:Path)->dict:
 """Build the host, Linux x64, and Windows x64 collaboration servers in one producer pass."""
 repo=repo.resolve()
 host=build(repo,target='host',stage_runtime=True)
 build(repo,target='linux-x64',stage_runtime=False)
 final=build(repo,target='windows-x64',stage_runtime=False)
 manifest_path=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Collaboration/collaboration.json'
 manifest=json.loads(manifest_path.read_text())
 required={'macos-arm64','linux-x64','windows-x64'} if platform.system()=='Darwin' and platform.machine()=='arm64' else {'linux-x64','windows-x64'}
 missing=sorted(required-set(manifest.get('targets') or {}))
 if missing: raise RuntimeError(f'collaboration all-target build incomplete; missing targets: {missing}')
 print('[collaboration] all targets ready: '+', '.join(sorted(manifest['targets'])),flush=True)
 return manifest

def stage_prebuilt_linux(repo:Path)->dict:
 repo=repo.resolve(); root=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Collaboration'; exe=root/'linux-x64/CinterCollabServer'
 if not exe.is_file(): raise RuntimeError(f'prebuilt Linux collaboration executable missing: {exe}')
 smoke=smoke_test(exe)
 manifest_path=root/'collaboration.json'
 if not manifest_path.is_file(): raise RuntimeError(f'collaboration manifest missing: {manifest_path}')
 manifest=json.loads(manifest_path.read_text())
 manifest.setdefault('smoke_tests',{})['linux-x64']={'status':'passed','health':smoke['health'],'graceful_shutdown':True}
 manifest_path.write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
 runtime=cinterforgeBuildsRootPath(repo)/'InteractiveFiction/Runtime/Collaboration'; runtime.mkdir(parents=True,exist_ok=True)
 shutil.copy2(exe,runtime/'CinterCollabServer')
 for name in ('browser','licenses'):
  src=root/name
  if src.is_dir(): shutil.rmtree(runtime/name,ignore_errors=True); shutil.copytree(src,runtime/name)
 if (root/'collaboration.json').is_file(): shutil.copy2(root/'collaboration.json',runtime/'collaboration.json')
 return {'schema':SCHEMA,'server':str(exe),'target':'linux-x64','prebuilt':True,'smoke_test':manifest['smoke_tests']['linux-x64']}

if __name__=='__main__':
 ap=argparse.ArgumentParser(); ap.add_argument('--repo-root',type=Path,required=True); ap.add_argument('--target',choices=('host','linux-x64','windows-x64','all'),default='host'); ap.add_argument('--stage-prebuilt-linux',action='store_true'); a=ap.parse_args()
 if a.stage_prebuilt_linux: stage_prebuilt_linux(a.repo_root)
 elif a.target=='all': build_all(a.repo_root)
 else: build(a.repo_root,target=a.target,stage_runtime=True)
