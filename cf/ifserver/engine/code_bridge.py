"""Shared CinterForge Code bridge used by IFPlayer and Code - OSS.

The bridge owns authoring-filesystem semantics only.  It can expose either one
physical root (the legacy/test contract) or a story-scoped virtual workspace
whose top-level folders map to authoritative CinterForge locations.  It never
executes IF turns; the browser remains the live interpreter/session authority.
"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Any


@dataclass(frozen=True)
class CodeMount:
    path: Path
    readonly: bool = False


@dataclass
class CodeBridge:
    root: Path | None = None
    compile_callback: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    mounts: dict[str, CodeMount | Path] = field(default_factory=dict)
    ui_dark: bool = False
    readonly_prefixes: tuple[str, ...] = ()
    virtual_tree_provider: Callable[[], list[dict[str, Any]]] | None = None
    virtual_file_reader: Callable[[str], bytes] | None = None

    def __post_init__(self) -> None:
        if self.root is not None:
            self.root = Path(self.root).expanduser().resolve()
            self.root.mkdir(parents=True, exist_ok=True)
        normalized: dict[str, CodeMount] = {}
        for name, value in self.mounts.items():
            key = str(name or '').replace('\\', '/').strip('/')
            if not key or '/' in key:
                raise ValueError(f'Code workspace mount must be one top-level name: {name!r}')
            mount = value if isinstance(value, CodeMount) else CodeMount(Path(value))
            normalized[key] = CodeMount(Path(mount.path).expanduser().resolve(), bool(mount.readonly))
        self.mounts = normalized
        self.readonly_prefixes = tuple(str(value or '').replace('\\', '/').strip('/') for value in self.readonly_prefixes if str(value or '').strip('/'))
        if self.root is None and not self.mounts:
            raise ValueError('CodeBridge requires a root or at least one mount')

    def _virtual_parts(self, value: str) -> tuple[str, ...]:
        relative = str(value or '').replace('\\', '/').lstrip('/')
        parts = tuple(part for part in relative.split('/') if part not in ('', '.'))
        if any(part == '..' for part in parts):
            raise ValueError(f'Path escapes CinterForge Code workspace: {value!r}')
        return parts

    def _resolve(self, value: str, *, write: bool = False) -> tuple[Path | None, bool]:
        parts = self._virtual_parts(value)
        if self.mounts:
            if not parts:
                return None, True
            mount = self.mounts.get(parts[0])
            if mount is None:
                raise FileNotFoundError('/' + '/'.join(parts))
            if write and mount.readonly:
                raise PermissionError(f'CinterForge Code mount is read-only: /{parts[0]}')
            candidate = mount.path.joinpath(*parts[1:]).resolve()
            if candidate != mount.path and mount.path not in candidate.parents:
                raise ValueError(f'Path escapes CinterForge Code mount: {value!r}')
            return candidate, mount.readonly
        assert self.root is not None
        if write and parts:
            virtual = '/'.join(parts)
            for prefix in self.readonly_prefixes:
                if virtual == prefix or virtual.startswith(prefix + '/'):
                    raise PermissionError(f'CinterForge Code path is read-only: /{prefix}')
        # Root-mode may be a controlled story facade containing CinterForge-created
        # symlinks to authoritative directories. Validate the virtual path lexically
        # (.. was rejected above) rather than resolving those intended links away.
        candidate = self.root.joinpath(*parts).absolute()
        if candidate != self.root and self.root not in candidate.parents:
            raise ValueError(f'Path escapes CinterForge Code workspace: {value!r}')
        return candidate, False

    def _workspace_revision(self) -> str:
        # This runs every 500 ms while Code - OSS watches the workspace.  The
        # workspace deliberately contains symlinks into authoritative CinterForge
        # trees, and those targets can disappear/change while we are scanning.
        # Hash directory entries themselves (lstat), never follow symlinks, and
        # tolerate a file vanishing between enumeration and metadata lookup.
        digest = hashlib.sha256()
        roots = [(name, mount.path) for name, mount in sorted(self.mounts.items())] if self.mounts else [('', self.root)]
        for prefix, root in roots:
            digest.update(prefix.encode('utf-8'))
            if root is None:
                digest.update(b':missing'); continue
            try:
                root_stat = root.lstat()
            except OSError:
                digest.update(b':missing'); continue
            digest.update(str(root_stat.st_mtime_ns).encode('ascii'))

            def _walk_error(exc: OSError) -> None:
                # Filesystem-authoritative means a transiently unreadable or
                # removed subtree is simply absent from this revision.
                digest.update((f'!{getattr(exc, "filename", "") or ""}').encode('utf-8', errors='surrogateescape'))

            for directory, dirnames, filenames in os.walk(root, topdown=True, followlinks=False, onerror=_walk_error):
                directory_path = Path(directory)
                dirnames.sort(key=str.casefold); filenames.sort(key=str.casefold)
                for name in (*dirnames, *filenames):
                    child = directory_path / name
                    try:
                        relative = child.relative_to(root).as_posix()
                        stat = child.lstat()
                    except (OSError, ValueError):
                        continue
                    digest.update(relative.encode('utf-8', errors='surrogateescape'))
                    if child.is_symlink(): kind = b'L'
                    elif child.is_dir(): kind = b'D'
                    else: kind = b'F'
                    digest.update(kind)
                    digest.update(str(stat.st_size).encode('ascii'))
                    digest.update(str(stat.st_mtime_ns).encode('ascii'))
        return digest.hexdigest()

    def _virtual_cloudflare(self, raw_path: str, op: str) -> dict[str, Any] | None:
        if self.virtual_tree_provider is None:
            return None
        parts = self._virtual_parts(raw_path)
        # Assets itself is physical because TestingGrounds is a local authoring
        # input. Inject the Cloudflare virtual root without materializing it.
        if parts == ("Assets",) and op == "read-directory":
            path, _ = self._resolve(raw_path)
            entries = []
            if path is not None and path.is_dir():
                entries = [{"name": child.name, "type": "directory" if child.is_dir() else "file"} for child in path.iterdir()]
            if not any(entry["name"] == "Cloudflare" for entry in entries):
                entries.append({"name": "Cloudflare", "type": "directory"})
            entries.sort(key=lambda entry: (entry["type"] != "directory", entry["name"].casefold()))
            return {"ok": True, "entries": entries}
        if len(parts) < 2 or parts[:2] != ("Assets", "Cloudflare"):
            return None
        rows = [row for row in (self.virtual_tree_provider() or []) if isinstance(row, dict)]
        rel_parts = parts[2:]
        rel = "/".join(rel_parts)
        paths = {}
        for row in rows:
            item = str(row.get("path") or "").replace("\\", "/").strip("/")
            if item:
                paths[item] = row
        if op == "stat":
            if not rel:
                return {"ok": True, "type": "directory", "size": 0, "mtime": 0}
            if rel in paths:
                return {"ok": True, "type": "file", "size": int(paths[rel].get("size") or 0), "mtime": 0}
            prefix = rel.rstrip("/") + "/"
            if any(item.startswith(prefix) for item in paths):
                return {"ok": True, "type": "directory", "size": 0, "mtime": 0}
            raise FileNotFoundError('/' + '/'.join(parts))
        if op == "read-directory":
            prefix = rel.rstrip("/") + "/" if rel else ""
            children = {}
            for item in paths:
                if prefix and not item.startswith(prefix):
                    continue
                tail = item[len(prefix):] if prefix else item
                if not tail:
                    continue
                first, sep, _rest = tail.partition("/")
                children[first] = "directory" if sep else "file"
            if rel and not children and rel not in paths:
                raise FileNotFoundError('/' + '/'.join(parts))
            return {"ok": True, "entries": [{"name": name, "type": children[name]} for name in sorted(children, key=str.casefold)]}
        if op == "read-file":
            if rel not in paths:
                raise FileNotFoundError('/' + '/'.join(parts))
            if self.virtual_file_reader is None:
                raise PermissionError("Cloudflare asset bytes are not available through this Code workspace")
            data = self.virtual_file_reader(rel)
            return {"ok": True, "data": base64.b64encode(data).decode("ascii"), "size": len(data)}
        if op in {"write-file", "create-directory", "delete", "rename"}:
            raise PermissionError("CinterForge Code Cloudflare assets are read-only")
        return None

    def execute(self, request: dict[str, Any]) -> dict[str, Any]:
        op = str(request.get('operation') or '').strip().casefold()
        raw_path = str(request.get('path') or '')
        virtual = self._virtual_cloudflare(raw_path, op)
        if virtual is not None:
            return virtual
        if op == 'workspace-state':
            return {'ok': True, 'revision': self._workspace_revision()}
        if op == 'set-theme':
            self.ui_dark = bool(request.get('dark'))
            return {'ok': True, 'dark': self.ui_dark}
        if op == 'get-theme':
            return {'ok': True, 'dark': self.ui_dark}
        if op == 'read-directory' and self.mounts and not self._virtual_parts(raw_path):
            return {'ok': True, 'entries': [{'name': name, 'type': 'directory'} for name in sorted(self.mounts, key=str.casefold)]}
        path, _readonly = self._resolve(raw_path, write=op in {'write-file','create-directory','delete','rename'})
        assert path is not None
        if op == 'stat':
            if not path.exists(): raise FileNotFoundError(str(path))
            stat = path.stat(); return {'ok': True, 'type': 'directory' if path.is_dir() else 'file', 'size': stat.st_size, 'mtime': int(stat.st_mtime * 1000)}
        if op == 'read-directory':
            if not path.is_dir(): raise NotADirectoryError(str(path))
            children = list(path.iterdir())
            if self.root is not None and path.absolute() == self.root.absolute():
                preferred = {'Cinter': 0, 'Project': 1, 'Output': 2, 'Assets': 3, 'Intermediates': 4}
                children.sort(key=lambda x: (preferred.get(x.name, 100), not x.is_dir(), x.name.casefold()))
            else:
                children.sort(key=lambda x: (not x.is_dir(), x.name.casefold()))
            entries = [{'name': child.name, 'type': 'directory' if child.is_dir() else 'file'} for child in children]
            return {'ok': True, 'entries': entries}
        if op == 'read-file':
            data = path.read_bytes(); return {'ok': True, 'data': base64.b64encode(data).decode('ascii'), 'size': len(data)}
        if op == 'write-file':
            path.parent.mkdir(parents=True, exist_ok=True)
            data = base64.b64decode(str(request.get('data') or '').encode('ascii'), validate=True)
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            # Save must be auditable: this is the physical filesystem target that
            # Code-OSS actually wrote, after following the intentional workspace
            # facade/symlink.  The host logs it for every explicit editor write.
            physical = path.resolve()
            return {'ok': True, 'size': len(data), 'physical_path': str(physical), 'sha256': digest}
        if op == 'create-directory':
            path.mkdir(parents=bool(request.get('parents', True)), exist_ok=bool(request.get('exist_ok', True))); return {'ok': True}
        if op == 'delete':
            if path.is_dir(): shutil.rmtree(path)
            else: path.unlink()
            return {'ok': True}
        if op == 'rename':
            target, _ = self._resolve(str(request.get('target') or ''), write=True); assert target is not None
            # Cross-mount rename is intentionally rejected; Path.replace would otherwise hide a copy boundary.
            source_top = self._virtual_parts(raw_path)[:1]; target_top = self._virtual_parts(str(request.get('target') or ''))[:1]
            if self.mounts and source_top != target_top: raise ValueError('Cannot rename across CinterForge Code mounts')
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not bool(request.get('overwrite')): raise FileExistsError(str(target))
            if target.exists(): shutil.rmtree(target) if target.is_dir() else target.unlink()
            path.replace(target); return {'ok': True}
        if op == 'compile':
            if self.compile_callback is None: raise RuntimeError('Inform compiler bridge is not configured')
            result = self.compile_callback(dict(request)); return {'ok': True, **dict(result or {})}
        raise ValueError(f'Unknown CinterForge Code operation: {op!r}')
