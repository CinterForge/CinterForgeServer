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
        if (source / "cf/io/CinterIO.py").is_file() and source == Path(__file__).resolve().parents[2]:
            return source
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
    return cinterforgeBuildsRootPath(repo_root) / "CinterForgeServer"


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


def cinterforgeSteamAppInstallRootPath(*, required=False):
    """Locate the persistent outer Steam CinterForge installation, without creating it.

    Prefer the host-resolved application location; otherwise consult known
    Steam library metadata. Never scan the user's files or invent a build path.
    Returns None on a build machine without Steam unless required=True.
    This lightweight export is also used by standalone Builds inventory and
    Cloudflare publishing; those commands must not import desktop runtime IO.
    """
    import re

    explicit = os.environ.get("CINTERFORGE_STEAM_APP_INSTALL_DIR", "").strip()
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Configured Steam app install root missing: {root}")
        return root

    storage = os.environ.get("CINTERFORGE_INSTALL_STORAGE_ROOT", "").strip()
    if storage:
        inner = Path(storage).expanduser().resolve()
        if inner.name != "CinterForge" or inner.parent.name != "CinterForge":
            raise ValueError(f"Invalid CinterForge installed storage root: {inner}")
        if not inner.parent.is_dir():
            raise FileNotFoundError(f"Steam installation missing: {inner.parent}")
        return inner.parent

    home = Path.home()
    steam_roots = [home / "Library/Application Support/Steam",
                   home / ".steam/steam", home / ".local/share/Steam"]
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
        if os.environ.get(env):
            steam_roots.append(Path(os.environ[env]) / "Steam")
    steam_roots.extend((Path("C:/Program Files (x86)/Steam"), Path("C:/Program Files/Steam")))
    libraries = []
    for root in steam_roots:
        library = root / "steamapps"
        libraries.append(library)
        metadata = library / "libraryfolders.vdf"
        if metadata.is_file():
            data = metadata.read_text(encoding="utf-8-sig", errors="replace")
            for value in re.findall(r'"path"\s*"([^"\n]+)"', data, flags=re.I):
                libraries.append(Path(value.replace("\\\\", "\\")) / "steamapps")
    matches = []
    for library in dict.fromkeys(libraries):
        if (library / "appmanifest_4032160.acf").is_file():
            installed = library / "common/CinterForge"
            if installed.is_dir():
                matches.append(installed.resolve())
    matches = list(dict.fromkeys(matches))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise RuntimeError("Multiple Steam CinterForge installations; configure CINTERFORGE_STEAM_APP_INSTALL_DIR")
    if required:
        raise FileNotFoundError("Steam CinterForge installation unavailable; set CINTERFORGE_STEAM_APP_INSTALL_DIR")
    return None
