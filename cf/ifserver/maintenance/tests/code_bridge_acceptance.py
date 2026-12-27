"""Deterministic acceptance for the CinterForge Code bridge and Code - OSS adapter.

This intentionally does not launch a browser.  It exercises the authoritative Python
bridge through HTTP and loads the production Code - OSS web extension under Node with
a small vscode API contract mock.  The staged workbench/extension layout is validated
separately before this test is invoked by update-data.
"""
from __future__ import annotations
import argparse, json, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
SERVER=Path(__file__).resolve().parents[4]
REPO=SERVER.parent
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
from cf.ifserver.maintenance.extension_bundle import authored_extension, render_extension_bundle
HARNESS=Path(__file__).with_name('codeoss_extension_acceptance.js')
def _compile(body:dict)->dict:
    return {'compiled':True,'artifact':'story.zblorb','diagnostics':[{'path':str(body.get('path') or '/story.ni'),'line':2,'column':3,'message':'fixture diagnostic'}]}
def run(codeoss_build:Path,node:Path)->None:
    from cf.ifserver.engine.code_bridge import CodeBridge
    workbench=codeoss_build/'out'/'vs'/'code'/'browser'/'workbench'/'workbench.html'
    staged_extension=codeoss_build/'extensions'/'cinterforge-if'/'extension.bundle.js'
    if not workbench.is_file(): raise RuntimeError(f'Staged Code - OSS workbench is missing: {workbench}')
    if not staged_extension.is_file(): raise RuntimeError(f'Staged CinterForge Code - OSS extension is missing: {staged_extension}')
    if staged_extension.read_bytes()!=render_extension_bundle(authored_extension()).encode(): raise RuntimeError('Staged CinterForge extension does not match maintained source')
    if not node.is_file(): raise RuntimeError(f'Pinned Code - OSS Node executable is missing: {node}')
    from cf.ifserver.engine.build_layout import if_intermediates_root
    tests=if_intermediates_root(REPO)/'Tests'; tests.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='CodeAcceptance-',dir=tests) as tmp:
        project=Path(tmp)/'project'; project.mkdir(); (project/'story.ni').write_text('"Acceptance" by CinterForge\nThe Lab is a room.\n',encoding='ascii')
        source=project/'Project/Source'; source.mkdir(parents=True); (source/'story.ni').write_text((project/'story.ni').read_text())
        bridge=CodeBridge(project,compile_callback=_compile); session={'last_command':'','last_response':'','current_room':'Lab'}
        class Handler(BaseHTTPRequestHandler):
            def _cors(self): self.send_header('Access-Control-Allow-Origin','*'); self.send_header('Access-Control-Allow-Headers','Content-Type')
            def do_OPTIONS(self): self.send_response(204); self._cors(); self.end_headers()
            def _json(self, payload, status=200):
                data=json.dumps(payload).encode('utf-8')
                try:
                    self.send_response(status); self._cors(); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            def do_GET(self):
                if self.path.startswith('/host/code-shell-output'):
                    # Production is a long-poll. Model that contract so the test
                    # also catches accidental client-side hot polling.
                    time.sleep(0.10)
                    self._json({'ok':True,'shell':'fixture','pid':1,'running':True,'rows':[],'created':True}); return
                if self.path.startswith('/host/player-session'):
                    time.sleep(0.10)
                    self._json({'ok':True,'revision':1,'player_session':dict(session)}); return
                self._json({'ok':False,'error':'not found'},404)
            def do_POST(self):
                length=int(self.headers.get('Content-Length') or 0); body=json.loads(self.rfile.read(length).decode('utf-8') or '{}'); status=200
                try:
                    if self.path=='/code/command': payload=bridge.execute(body)
                    elif self.path=='/player/command':
                        command=str(body.get('command') or ''); session.update(last_command=command,last_response=f'SESSION:{command}'); payload={'ok':True,'player_session':dict(session)}
                    elif self.path=='/host/code-terminal-command':
                        # Production routes the Code PTY through the standalone host to
                        # the browser-owned CinterIFSession.  This deterministic fixture
                        # models that completed browser round-trip without moving gameplay
                        # authority into Python.
                        command=str(body.get('command') or ''); session.update(last_command=command,last_response=f'SESSION:{command}'); payload={'ok':True,'player_session':dict(session)}
                    elif self.path=='/player/session': payload={'ok':True,'player_session':dict(session)}
                    elif self.path=='/host/code-shell-open': payload={'ok':True,'id':str(body.get('id') or 'terminal-1'),'shell':'fixture','pid':1}
                    elif self.path in ('/host/code-shell-write','/host/code-shell-close'): payload={'ok':True}
                    else: status,payload=404,{'ok':False,'error':'not found'}
                except FileNotFoundError as exc: status,payload=404,{'ok':False,'error':str(exc),'error_code':'not_found'}
                except Exception as exc: status,payload=400,{'ok':False,'error':str(exc)}
                data=json.dumps(payload).encode('utf-8'); self.send_response(status); self._cors(); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
            def log_message(self,*_args): pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler); thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        try:
            base=f'http://127.0.0.1:{server.server_address[1]}'
            completed=subprocess.run([str(node),str(HARNESS),str(staged_extension),base],cwd=str(SERVER),text=True,capture_output=True,timeout=30)
            if completed.stdout: print(completed.stdout,end='')
            if completed.returncode!=0: raise RuntimeError('Code - OSS extension contract acceptance failed:\n'+(completed.stderr or completed.stdout or 'unknown failure'))
            if (project/'story.ni').read_text(encoding='utf-8')!='Changed from Code OSS\n': raise RuntimeError('Code - OSS filesystem save did not reach authoritative project')
            if session['last_command']!='WEST': raise RuntimeError('Code - OSS terminal did not reach authoritative IF session')
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)
    print('[codeoss acceptance] PASS deterministic CodeBridge + staged extension contract',flush=True)
def main()->int:
    p=argparse.ArgumentParser(); p.add_argument('--codeoss-build',type=Path,required=True); p.add_argument('--node',type=Path,required=True); a=p.parse_args(); run(a.codeoss_build.resolve(),a.node.resolve()); return 0
if __name__=='__main__': raise SystemExit(main())
