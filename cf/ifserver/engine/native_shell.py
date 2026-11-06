from __future__ import annotations
import codecs, os, queue, shutil, subprocess, threading, time
from pathlib import Path

class NativeShellSession:
    def __init__(self, repo_root: Path):
        self.repo_root=Path(repo_root).resolve(); self._out=queue.Queue(); self._seq=0; self._lock=threading.Lock(); self._output_ready=threading.Condition(); self._master_fd=None; self._decoder=codecs.getincrementaldecoder('utf-8')(errors='replace')
        env=os.environ.copy(); server=str(self.repo_root/'CinterForgeServer'); env['PYTHONPATH']=server+(os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        if os.name=='nt':
            argv=['powershell.exe','-NoLogo','-NoExit','-Command','-']; self.shell_name='PowerShell'
            self.process=subprocess.Popen(argv,cwd=str(self.repo_root),env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=False,bufsize=0,creationflags=getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0))
            threading.Thread(target=self._pipe_reader,daemon=True).start()
        else:
            import pty
            executable='/bin/zsh' if Path('/bin/zsh').is_file() else (shutil.which('zsh') or shutil.which('bash'))
            if not executable: raise RuntimeError('No POSIX shell is available')
            self.shell_name='zsh' if Path(executable).name=='zsh' else Path(executable).name
            # A real PTY is required here. Piping an interactive zsh is not a terminal:
            # it emits prompt-control artifacts and forces the browser to invent a fake
            # prompt. The PTY lets zsh render its own real prompt and terminal behavior.
            master,slave=pty.openpty(); self._master_fd=master
            self.process=subprocess.Popen([executable,'-i'],cwd=str(self.repo_root),env=env,stdin=slave,stdout=slave,stderr=slave,bufsize=0,start_new_session=True,close_fds=True)
            os.close(slave); threading.Thread(target=self._pty_reader,daemon=True).start()
    def _put(self,data:bytes):
        if not data:return
        with self._lock:self._seq+=1;seq=self._seq
        text=self._decoder.decode(data, final=False)
        if text:
            self._out.put((seq,text))
            with self._output_ready:
                self._output_ready.notify_all()
    def _pipe_reader(self):
        assert self.process.stdout
        while True:
            data=self.process.stdout.read(4096)
            if not data:break
            self._put(data)
    def _pty_reader(self):
        assert self._master_fd is not None
        while True:
            try:data=os.read(self._master_fd,4096)
            except OSError:break
            if not data:break
            self._put(data)
    def write(self,text:str):
        if self.process.poll() is not None: raise RuntimeError(f'{self.shell_name} exited with status {self.process.returncode}')
        data=str(text).encode('utf-8')
        if self._master_fd is not None: os.write(self._master_fd,data)
        else:
            assert self.process.stdin; self.process.stdin.write(data); self.process.stdin.flush()
    def command(self,text:str): self.write(str(text).rstrip('\r\n')+'\n')
    def poll(self, wait_seconds: float = 0.0):
        rows=[]
        deadline=time.monotonic()+max(0.0,float(wait_seconds or 0.0))
        while True:
            while True:
                try:
                    seq,text=self._out.get_nowait()
                    rows.append({'seq':seq,'text':text})
                except queue.Empty:
                    break
            if rows or self.process.poll() is not None or wait_seconds <= 0:
                break
            remaining=deadline-time.monotonic()
            if remaining <= 0:
                break
            with self._output_ready:
                self._output_ready.wait(timeout=remaining)
        return {'ok':True,'shell':self.shell_name,'pid':self.process.pid,'running':self.process.poll() is None,'rows':rows}
    def close(self):
        if self.process.poll() is None:
            try:self.command('exit')
            except Exception:pass
        if self._master_fd is not None:
            try:os.close(self._master_fd)
            except OSError:pass
            self._master_fd=None
