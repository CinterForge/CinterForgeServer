"""Native Java console I/O, command barriers, and orderly shutdown.

The embedding application owns authorization and application-specific events.
Only trusted host code calls send/batch; this is not a public network listener.
"""
import queue
import re
import subprocess
import threading
import time
import uuid


class JavaConsole:
    """Drive one existing native Java process; subclasses supply event hooks."""
    @staticmethod
    def log(message):
        print('[CinterForge Java] ' + message, flush=True)

    def handle_line(self, line, message):
        """Return False to suppress private application events from the queue."""
        print(line, end='', flush=True)
        return True

    def poll_requests(self):
        """Optional application mailbox polling before waiting for a reply."""

    def consume_request(self, line):
        """Return True for a consumed application mailbox reply."""
        return False

    def __init__(self, command, root):
        self.proc = subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding='utf-8', errors='replace', bufsize=1)
        self.lines = queue.Queue()
        def read():
            try:
                for line in self.proc.stdout:
                    message = line.rstrip()
                    if self.handle_line(line, message):
                        self.lines.put(message)
            except Exception as error:
                # Report a failed reader to the waiting caller immediately.
                self.lines.put(error)
            finally:
                self.lines.put(None)
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def send(self, command):
        if self.proc.poll() is not None:
            raise RuntimeError(f'Java server exited: {self.proc.returncode}')
        self.proc.stdin.write(command + '\n')
        self.proc.stdin.flush()

    def wait(self, predicate, timeout, *, reject_errors=True):
        end = time.monotonic() + timeout
        result = []
        heartbeat = time.monotonic() + 15
        while time.monotonic() < end:
            self.poll_requests()
            try:
                line = self.lines.get(timeout=min(1, max(.01, end - time.monotonic())))
            except queue.Empty:
                if time.monotonic() >= heartbeat:
                    self.log('Waiting for server response...')
                    heartbeat = time.monotonic() + 15
                continue
            if isinstance(line, Exception):
                raise RuntimeError(f'Java server output reader failed: {line}') from line
            if line is None:
                raise RuntimeError('Java server exited before completing the requested operation')
            if self.consume_request(line):
                continue
            result.append(line)
            if reject_errors and any(s in line for s in ('Unknown or incomplete command', 'Incorrect argument for command', 'Incomplete (expected', '<--[HERE]', 'That position is not loaded', 'Too many blocks', 'No chunk was marked')):
                raise RuntimeError('Java command failed: ' + line)
            if predicate(line):
                return result
        raise RuntimeError('Timed out waiting for Java server response')

    @staticmethod
    def said(line, token):
        return bool(re.search(r'\[Server\] ' + re.escape(token) + r'\s*$', line))

    def batch(self, commands, timeout=120):
        token = 'CINTER_DONE_' + uuid.uuid4().hex
        for command in commands:
            self.send(command)
        self.send('say ' + token)
        return self.wait(lambda line: self.said(line, token), timeout)

    def loaded(self, chunks):
        # Check every target chunk, not just a corner or elapsed sleep.
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            token = 'CINTER_LOADED_' + uuid.uuid4().hex
            checks = ' '.join(f'if loaded {x*16} 64 {z*16}' for x,z in chunks)
            lines = self.batch([f'execute in minecraft:overworld {checks} run say {token}'])
            if any(self.said(line, token) for line in lines):
                return
            time.sleep(1)
        raise RuntimeError('Requested Java chunks did not become fully loaded')

    def stop(self):
        if self.proc.poll() is None:
            try:
                self.send('stop')
                self.proc.wait(timeout=180)
            except (OSError, subprocess.TimeoutExpired, RuntimeError):
                self.proc.kill()
                self.proc.wait(timeout=20)
                raise RuntimeError('Java server failed to stop cleanly')
        self.reader.join(timeout=5)
        if self.proc.returncode:
            raise RuntimeError(f'Java server stopped with exit {self.proc.returncode}')

