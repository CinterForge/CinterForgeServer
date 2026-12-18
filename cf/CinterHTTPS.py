"""Verified HTTPS transport for build-time upstream artifact acquisition.

macOS uses the system HTTPS client so relocated Python/OpenSSL CA paths do not
break clean developer installations. Explicit user trust overrides are retained.
Artifact identity and content integrity remain the responsibility of each owner.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request


def mac_download_environment() -> tuple[dict, str]:
    env = dict(os.environ)
    ca = env.get('SSL_CERT_FILE', '')
    managed = env.pop('CINTERFORGE_MANAGED_CA_FILE', '')
    if ca and managed and Path(ca).resolve() == Path(managed).resolve():
        env.pop('SSL_CERT_FILE', None)
        ca = ''
    # An explicitly configured curl CA file takes precedence. Never suppress
    # private trust roots or disable verification to make an acquisition pass.
    return env, env.get('CURL_CA_BUNDLE') or ca


def download(url: str, destination: Path, *, timeout: int = 120,
             headers: dict[str, str] | None = None) -> None:
    """Download once; publish the destination only after successful transport."""
    destination = Path(destination)
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f'Expected an HTTPS artifact URL: {url}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='https-acquire-', dir=destination.parent) as scratch:
        pending = Path(scratch) / 'download'
        if sys.platform == 'darwin':
            env, ca = mac_download_environment()
            command = ['/usr/bin/curl', '--disable', '--fail', '--silent', '--show-error',
                       '--location', '--proto', '=https', '--proto-redir', '=https',
                       '--connect-timeout', '20', '--max-time', str(timeout)]
            if ca:
                command += ['--cacert', ca]
            for name, value in (headers or {}).items():
                if '\r' in name or '\n' in name or '\r' in value or '\n' in value:
                    raise ValueError('Invalid HTTPS request header')
                command += ['--header', f'{name}: {value}']
            command += ['--output', str(pending), '--url', url]
            result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            if result.returncode:
                raise RuntimeError(f'macOS HTTPS download failed (curl exit {result.returncode}): '
                                   f'{result.stderr.strip()}; URL: {url}; trust: {ca or "system default"}; '
                                   f'Python: {sys.executable}')
        else:
            request = urllib.request.Request(url, headers=headers) if headers else url
            with urllib.request.urlopen(request, timeout=timeout) as response, pending.open('wb') as output:
                shutil.copyfileobj(response, output, 1024 * 1024)
        if not pending.is_file() or not pending.stat().st_size:
            raise RuntimeError(f'Empty HTTPS artifact: {url}')
        pending.replace(destination)


def retrieve(url: str, destination: Path) -> None:
    """Preserve existing non-macOS urlretrieve behavior for older owners."""
    if sys.platform == 'darwin':
        download(url, destination, timeout=600)
    else:
        urllib.request.urlretrieve(url, destination)
