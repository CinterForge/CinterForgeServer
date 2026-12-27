"""Lightweight, centralized developer workspace paths.

Importable by standalone Setup/Build Python without importing the server's
GPU, web, or runtime dependencies. All repository layout knowledge lives here.
"""
from pathlib import Path
import os


# Known source checkouts are used only to identify an existing workspace.
# No authored inputs are discovered by traversing Builds or other generated trees.
_SOURCE_SIBLINGS = (
    "CinterForgeAudio", "CinterForgeOS", "CinterForgeImage", "cinterforge-FEX",
    "cinterforge-kosmickrisp-mesa", "cinterforge-libkrun",
    "cinterforge-moltenvk", "cinterforge-spirv-cross",
    "cinterforge-virglrenderer",
)


def cinterforgeSourceRootPath(repo_root=None):
    """Resolve the public Server checkout that owns the ./Cinter command.

    Source repositories are siblings of Builds.  Never infer a workspace from
    the retired CinterForgeSteam directory or generated state.
    """
    packaged = os.environ.get("CINTERFORGE_IF_TOOLCHAIN_ROOT", "").strip()
    if packaged:
        source = Path(packaged).expanduser().resolve() / "CinterForgeServer"
        imported = Path(__file__).resolve().parents[2]
        if (source / "cf/io/CinterIO.py").is_file() and source == imported:
            return source
        # Terminal developer sessions and the Plugins development producer use
        # the current sibling Server with sealed RuntimeEnv native tools. The
        # native host already supplies its mode and shared Builds authority;
        # do not require a separate lifecycle flag in an editor subprocess.
        mode = os.environ.get("CINTER_TERMINAL_RUNTIME_MODE")
        terminal_dev = mode == "developer"
        producer_dev = mode != "installed" and os.environ.get("CINTERFORGE_LOCAL_DEV") == "1"
        if terminal_dev or producer_dev:
            storage = os.environ.get("CINTERFORGE_STORAGE_ROOT", "").strip()
            if storage:
                builds = Path(storage).expanduser()
                shared = os.environ.get("CINTER_BUILDS_ROOT", "").strip()
                if (builds.is_absolute() and builds.name == "Builds" and not builds.is_symlink()
                        and (not terminal_dev or (shared and Path(shared).is_absolute()
                             and Path(shared).resolve() == builds.resolve()))
                        and imported == builds.resolve().parent / "CinterForgeServer"
                        and (imported / "CinterCore.py").is_file()
                        and (source / "cf/io/CinterIO.py").is_file()
                        and (source.parent / "Tools/manifest.json").is_file()):
                    return imported
        raise RuntimeError("Invalid packaged IF toolchain root")
    starts = [repo_root, os.environ.get("CINTER_REPO_ROOT"),
              os.environ.get("CINTER_HOPE_ROOT"), __file__]
    for start in starts:
        if not start:
            continue
        path = Path(start).expanduser().resolve()
        if path.is_file():
            path = path.parent
        for candidate in (path, *path.parents):
            source = (candidate if candidate.name == "CinterForgeServer"
                      else candidate / "CinterForgeServer")
            if ((source / "cf/io/CinterIO.py").is_file()
                    and (source / "CinterCore.py").is_file()):
                return source.resolve()
    raise RuntimeError("Cannot locate sibling CinterForgeServer checkout")


def cinterforgeWorkspaceRootPath(repo_root=None):
    """Return the common parent of the independently owned source repos."""
    return cinterforgeSourceRootPath(repo_root).parent


def cinterforgeSiblingRepoPath(name, repo_root=None):
    """Resolve a named sibling checkout without traversing an output tree."""
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError(f"Invalid sibling repository name: {name!r}")
    source = cinterforgeSourceRootPath(repo_root)
    # The Terminal-owned checkout is nested inside the shared Builds tree.
    # Other managed dependencies are siblings of that checkout; the existing
    # Terminal build helpers remain in the actual producer source repository.
    # Never infer or search for a different Builds tree inside a checkout.
    if name == "CinterForgeTerminal" and os.environ.get("CINTER_BUILDS_ROOT"):
        builds = cinterforgeBuildsRootPath(repo_root)
        if source.is_relative_to(builds):
            return builds.parent / name
    return source.parent / name


def cinterforgeServerRootPath(repo_root=None):
    return cinterforgeSiblingRepoPath("CinterForgeServer", repo_root)


def cinterforgeWebAppRootPath(repo_root=None):
    return cinterforgeSiblingRepoPath("CinterForgeWebApp", repo_root)


def cinterforgeDesktopRootPath(repo_root=None):
    return cinterforgeSiblingRepoPath("CinterForgeSteam", repo_root)


def cinterforgePluginsRootPath(repo_root=None):
    return cinterforgeSiblingRepoPath("CinterForgePlugins", repo_root)


def cinterforgeBuildsRootPath(repo_root=None):
    """Shared generated-artifact root; nested consumers receive it explicitly.

    CINTER_BUILDS_ROOT is the existing lifecycle contract used by Terminal's
    managed backend and CraftMaster. Never create a second Builds tree inside
    a Terminal-managed checkout. Ordinary sibling builds retain their path.
    """
    source = cinterforgeSourceRootPath(repo_root)
    if os.environ.get("CINTERFORGE_IF_TOOLCHAIN_ROOT"):
        configured = os.environ.get("CINTERFORGE_STORAGE_ROOT", "").strip()
        if not configured or not Path(configured).expanduser().is_absolute():
            raise RuntimeError("Packaged IF tools require an explicit writable workspace storage root")
        return Path(configured).expanduser().resolve()
    configured = os.environ.get("CINTER_BUILDS_ROOT", "").strip()
    if configured:
        root = Path(configured).expanduser()
        if not root.is_absolute() or root.name != "Builds" or root.is_symlink():
            raise ValueError("CINTER_BUILDS_ROOT must identify the absolute shared Builds directory")
        root = root.resolve()
        if source.parent != root.parent and not source.is_relative_to(root):
            raise ValueError("Server checkout is outside the configured Builds workspace")
        if root.is_relative_to(source):
            raise ValueError("Builds must not be inside the Server source checkout")
        return root
    if any(parent.name == "Builds" for parent in source.parents):
        raise RuntimeError("Nested Server checkout requires CINTER_BUILDS_ROOT from its owning lifecycle")
    return source.parent / "Builds"


def cinterforgeServerBuildsRootPath(repo_root=None):
    """Server-owned generated environments, runtime packages and lifecycle state."""
    return cinterforgeBuildsRootPath(repo_root) / "Applications/CinterForgeServer"


def cinterforgeAssetsRootPath(repo_root=None):
    """Authoritative shared editable asset library for IF and Converter."""
    return cinterforgeBuildsRootPath(repo_root) / "Assets"


def cinterforgeContentPacksRootPath(repo_root=None):
    """Shared editable Pack project inputs under Builds/Assets/ContentPacks.

    Not a repository checkout or an installed/published Pack; do not create
    directories as a side effect of reading this path.
    """
    return cinterforgeAssetsRootPath(repo_root) / "ContentPacks"


def cinterforgeConverterContentPacksRootPath(repo_root=None):
    """Compatibility alias for callers migrating to shared Pack project data."""
    return cinterforgeContentPacksRootPath(repo_root)


def cinterforgeDatabasesRootPath(repo_root=None):
    return cinterforgeBuildsRootPath(repo_root) / "Databases"


def cinterforgeRegistryRootPath(repo_root=None):
    """Resolve the Registry warehouse or the native Desktop runtime Registry.

    Setup/Build uses the sibling Builds warehouse. The native Card service has
    no source checkout: its host supplies immutable application resources and
    a separate writable product storage root before importing CinterCore.
    Do not route runtime Registry access through developer checkout discovery.
    """
    desktop_app = os.environ.get("CINTERFORGE_DESKTOP_APP_ROOT", "").strip()
    if desktop_app:
        app = Path(desktop_app).expanduser()
        storage_value = os.environ.get("CINTERFORGE_INSTALL_STORAGE_ROOT", "").strip()
        storage = Path(storage_value).expanduser()
        if not app.is_absolute() or not app.is_dir():
            raise RuntimeError("Desktop Registry requires an existing absolute application root")
        if not storage_value or not storage.is_absolute() or not storage.is_dir():
            raise RuntimeError("Desktop Registry requires an existing absolute CINTERFORGE_INSTALL_STORAGE_ROOT")
        app = app.resolve()
        storage = storage.resolve()
        registry = storage / "Registry"
        if registry.is_symlink():
            raise RuntimeError(f"Desktop Registry cannot be a symlink: {registry}")
        if (os.environ.get("CINTER_TERMINAL_RUNTIME_MODE") != "developer"
                and registry.is_relative_to(app)):
            raise RuntimeError(f"Installed Desktop Registry must be outside application resources: {registry}")
        return registry
    return cinterforgeBuildsRootPath(repo_root) / "Registry"


def cinterforgeRegistrySourcePath(repo_root=None):
    return cinterforgeRegistryRootPath(repo_root) / "UCReg"


def cinterforgeRegistryInputPath(repo_root=None):
    return cinterforgeRegistryRootPath(repo_root) / "Input"


def cinterforgeRegistryOutputPath(repo_root=None):
    return cinterforgeRegistryRootPath(repo_root) / "Output"


import platform

def application_root(explicit=None, *, create=False):
    """Resolve the one native per-user CinterForge root, without Steam discovery."""
    value = explicit or os.environ.get('CINTERFORGE_ROOT')
    if value:
        root = Path(value).expanduser()
    else:
        system = platform.system()
        home = Path.home()
        if system != 'Windows':
            import pwd
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        if system == 'Darwin':
            root = home / 'Library/Application Support/CinterForge'
        elif system == 'Windows':
            root = Path(os.environ.get('LOCALAPPDATA') or home / 'AppData/Local') / 'CinterForge'
        else:
            base = Path(os.environ.get('XDG_DATA_HOME') or home / '.local/share')
            root = base / 'CinterForge'
    if not root.is_absolute() or root.is_symlink() or (root.exists() and not root.is_dir()):
        raise ValueError(f'Unsafe CinterForge application root: {root}')
    if any(part.casefold() == 'steamapps' for part in root.resolve().parts):
        raise ValueError(f'CinterForge root cannot be inside Steam: {root}')
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def native_progress_root(*, create=False):
    """Runtime scratch belongs to the native user root, never Build output."""
    root = application_root(os.environ.get('CINTERFORGE_DESKTOP_USER_DATA_ROOT') or None, create=create)
    path = root / 'Progress'
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise ValueError(f'Unsafe CinterForge Progress directory: {path}')
    if create:
        path.mkdir(exist_ok=True)
    return path


def local_card_identity(root=None):
    """Immutable local Card identity; not an authenticated hosted account grant."""
    import json
    import os
    import re
    import secrets
    import string
    import tempfile
    root = application_root(root, create=True)
    settings = root / 'Settings'
    if settings.is_symlink():
        raise RuntimeError('Unsafe local identity settings directory')
    settings.mkdir(exist_ok=True)
    path = settings / 'Identity.json'
    if path.is_symlink():
        raise RuntimeError('Unsafe local identity file')
    if not path.exists():
        code = secrets.choice(string.ascii_uppercase) + ''.join(
            secrets.choice(string.ascii_uppercase + string.digits) for _ in range(5))
        # Publish the complete identity atomically without overwriting a concurrent first launch.
        fd, temporary = tempfile.mkstemp(prefix='Identity-', suffix='.json', dir=settings)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump({'schema': 'cinterforge.local-identity.v1', 'cinterforge_id': code}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temporary)
    if path.is_symlink():
        raise RuntimeError('Unsafe local identity file')
    identity = json.loads(path.read_text(encoding='utf-8'))
    code = identity.get('cinterforge_id', '')
    if identity.get('schema') != 'cinterforge.local-identity.v1' or not re.fullmatch(r'[A-Z][A-Z0-9]{5}', code):
        raise RuntimeError('Invalid persisted CinterForge identity; refusing to regenerate it')
    return {'cinterforge_id': code, 'active_publisher_code': code, 'collection_owner_folder': f'Local ({code})'}


def cinterforgeApplicationRootPath(*, required=False):
    root = application_root()
    if root.is_dir():
        return root
    if required:
        raise FileNotFoundError(f'CinterForge application root missing: {root}')
    return None



def native_collection_asset_path(native_root, relative, *, must_exist=True):
    """Resolve only the installed native Card/Catalog/PlugIns authorities."""
    root = application_root(native_root)
    parts = relative.split('/')
    if (len(parts) < 2 or parts[0] not in ('Cards', 'Catalog', 'PlugIns')
            or any(not part or part in ('.', '..') or part.startswith('.')
                   or '\\' in part or ':' in part or '\x00' in part for part in parts)):
        return None
    candidate = root.joinpath(*parts)
    if any(p.is_symlink() for p in (candidate, *candidate.parents)
           if p == root or root in p.parents):
        return None
    if not candidate.resolve().is_relative_to(root):
        return None
    if must_exist and not candidate.is_file():
        return None
    return candidate
