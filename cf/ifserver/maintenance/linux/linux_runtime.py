#!/usr/bin/env python3
"""Command-line Linux execution harness for CinterForge development.

On macOS 26+ / Apple silicon this uses Apple's ``container`` CLI.  Apple's
container runtime is built on Virtualization.framework and gives each container
its own lightweight Linux VM.  The CinterForge repository is mounted at
``/workspace`` so Linux executes the same maintained sources as the host.

This module deliberately contains no Interactive-Fiction-specific solver logic;
it is the host adapter for the canonical Linux runtime used by ifplayer and other
server-side tests (Minecraft is the second acceptance test).
"""
from __future__ import annotations

from ...engine.process_launch import run_process
from cinter.io.HopeFileIO import cinterforgeBuildsRootPath

import json
import os
import tempfile
import urllib.request
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys

CONTAINER_NAME = "cinterforge-linux"
IMAGE = "docker.io/library/debian:bookworm-slim"
GUEST_REPO = "/workspace"
GUEST_BUILDS = "/builds"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _builds_root() -> Path:
    return cinterforgeBuildsRootPath(_repo_root())


def _run(argv: list[str], *, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    print("[ifplayer-linux] > " + shlex.join(argv), flush=True)
    return run_process(argv, check=check, text=True, capture_output=capture, hide_window=False)


def _install_container() -> str:
    """Install Apple's latest signed container package from its official GitHub release."""
    api = "https://api.github.com/repos/apple/container/releases/latest"
    print("[ifplayer-linux] Apple container CLI missing; installing latest signed release...", flush=True)
    request = urllib.request.Request(api, headers={"Accept": "application/vnd.github+json", "User-Agent": "CinterForge"})
    with urllib.request.urlopen(request, timeout=30) as response:
        release = json.load(response)
    assets = release.get("assets") or []
    candidates = [
        asset for asset in assets
        if str(asset.get("name", "")).endswith(".pkg")
        and "unsigned" not in str(asset.get("name", "")).casefold()
        and asset.get("browser_download_url")
    ]
    if not candidates:
        raise RuntimeError("Apple's latest container release does not expose a signed .pkg installer")
    asset = candidates[0]
    with tempfile.TemporaryDirectory(prefix="cinterforge-container-") as temp_dir:
        package = Path(temp_dir) / str(asset["name"])
        print(f"[ifplayer-linux] Downloading {asset['name']} ({release.get('tag_name', 'latest')})...", flush=True)
        urllib.request.urlretrieve(str(asset["browser_download_url"]), package)
        _run(["sudo", "/usr/sbin/installer", "-pkg", str(package), "-target", "/"])
    binary = shutil.which("container")
    if not binary and Path("/usr/local/bin/container").is_file():
        binary = "/usr/local/bin/container"
    if not binary:
        raise RuntimeError("Apple container installer completed but the container CLI is still unavailable")
    return binary


def _container(*, install: bool = False) -> str:
    binary = shutil.which("container")
    if binary:
        return binary
    if install:
        return _install_container()
    raise RuntimeError("Apple container CLI is unavailable; run `ifplayer linux setup` to install it")


def _require_supported_host() -> None:
    system = platform.system()
    if system == "Darwin":
        if platform.machine().casefold() not in {"arm64", "aarch64"}:
            raise RuntimeError("Apple container Linux runtime requires Apple silicon")
        return
    if system == "Windows":
        raise RuntimeError("Linux runtime is not supported on Windows; use native Windows Bedrock")
    if system == "Linux":
        return
    raise RuntimeError("ifplayer linux supports native Linux or macOS Apple container")


def _ensure_system(binary: str) -> None:
    # system start is idempotent. Explicitly authorize installation of Apple's
    # recommended Linux kernel so first-run setup never stops at the default
    # interactive [Y/n] kernel prompt. This is the documented non-interactive
    # form of the command; subsequent starts simply reuse the installed kernel.
    _run([binary, "system", "start", "--enable-kernel-install"])


def _container_exists(binary: str) -> bool:
    result = _run([binary, "list", "--all"], check=False, capture=True)
    if result.returncode != 0:
        return False
    return any(CONTAINER_NAME in line for line in result.stdout.splitlines())


def _ensure_container(binary: str) -> None:
    repo = _repo_root().resolve()
    if not _builds_root().is_dir():
        raise RuntimeError(f"External Builds directory missing: {_builds_root()}")
    if not _container_exists(binary):
        _run([
            binary, "run", "--detach", "--name", CONTAINER_NAME,
            "--cpus", os.environ.get("CINTERFORGE_LINUX_CPUS", "4"),
            "--memory", os.environ.get("CINTERFORGE_LINUX_MEMORY", "8g"),
            "--volume", f"{repo}:{GUEST_REPO}",
            "--volume", f"{_builds_root().resolve()}:{GUEST_BUILDS}",
            IMAGE, "sleep", "infinity",
        ])
        return
    # An existing container may predate the external Builds mount. Do not reuse it silently.
    mount_info = _run([binary, "inspect", CONTAINER_NAME], check=False, capture=True)
    if mount_info.returncode != 0 or GUEST_BUILDS not in mount_info.stdout:
        raise RuntimeError("Existing Linux container lacks /builds mount; run ifplayer linux reset, then setup")
    # Starting an already-running container may fail, so inspect the normal list.
    running = _run([binary, "list"], check=False, capture=True)
    if CONTAINER_NAME not in running.stdout:
        _run([binary, "start", CONTAINER_NAME])


def _exec(binary: str, command: str, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return _run([binary, "exec", "--tty", CONTAINER_NAME, "bash", "-lc", command], check=check)


def setup(*, cuda: bool = False) -> int:
    """Create the canonical Debian guest and run the real CinterForge setup."""
    _require_supported_host()
    if platform.system() == "Linux":
        setup_script = _repo_root() / "CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"
        args = ["bash", str(setup_script), "--runtime-only"]
        if cuda:
            args.append("--linux-cuda")
        _run(args)
        return verify()
    binary = _container(install=True)
    _ensure_system(binary)
    _ensure_container(binary)
    _exec(binary, "apt-get update && apt-get install -y bash ca-certificates curl sudo python3 python3-venv")
    setup_script = f"{GUEST_REPO}/CinterForgeServer/cinter/build_cinterforge/setup_cinterforge.sh"
    _exec(binary, f"cd {shlex.quote(GUEST_REPO)} && CINTERFORGE_LINUX_HOST=apple-container bash {shlex.quote(setup_script)} --runtime-only" + (" --linux-cuda" if cuda else ""))
    return verify(binary)


def _find_bedrock_server() -> Path | None:
    """Locate only the staged Linux Bedrock Dedicated Server."""
    server = _builds_root() / "CraftMaster" / "Server" / "Linux" / "Server" / "bedrock_server"
    return server if server.is_file() else None


def _verify_bedrock_binary(server: Path) -> None:
    """Check the staged Linux executable without starting a persistent server."""
    # Microsoft's Linux Bedrock Dedicated Server is an x86-64 ELF binary.
    # A generic ELF check would also accept incompatible ARM or 32-bit builds.
    with server.open("rb") as executable:
        header = executable.read(20)
    if len(header) < 20 or header[:4] != b"\x7fELF":
        raise RuntimeError(f"Bedrock server is not a Linux ELF executable: {server}")
    if header[4] != 2 or header[5] != 1 or header[18:20] != b"\x3e\x00":
        raise RuntimeError(f"Bedrock server is not a Linux x86-64 ELF executable: {server}")
    if not os.access(server, os.X_OK):
        raise RuntimeError(f"Bedrock server is not executable: {server}")


def _find_zmachine_tester(repo: Path) -> str | None:
    """Return a genuine Frotz executable suitable for snapshot traversal."""
    candidates: list[str] = []
    configured = os.environ.get("CINTERFORGE_ZMACHINE_TESTER", "").strip()
    if configured:
        candidates.append(configured)
    for name in ("dfrotz", "frotz"):
        resolved = shutil.which(name)
        if resolved:
            candidates.append(resolved)
    candidates.extend([
        str(Path(__file__).resolve().with_name("dfrotz")),
        "/usr/games/dfrotz", "/usr/games/frotz",
        "/usr/local/games/dfrotz", "/usr/local/games/frotz",
        str(_builds_root() / "Tools/dfrotz/dfrotz"),
    ])
    seen: set[str] = set()
    for raw in candidates:
        path = Path(raw)
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if "frotz" not in path.name.casefold() or not path.is_file() or not os.access(path, os.X_OK):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"Interpreter: libfizmo" in data:
            continue
        return str(path)
    return None


def verify(binary: str | None = None) -> int:
    """Verify Interactive Fiction runtime prerequisites. Bedrock is checked separately."""
    _require_supported_host()
    if platform.system() == "Linux":
        python = _builds_root() / "Linux/hopeenv/bin/python"
        if not python.is_file():
            raise RuntimeError(f"Linux runtime Python missing: {python}")
        tester = _find_zmachine_tester(_repo_root())
        if not tester:
            raise RuntimeError("Linux runtime requires genuine Frotz/dfrotz")
        _run([str(python), "--version"])
        return 0
    binary = binary or _container()
    _ensure_system(binary)
    _ensure_container(binary)
    command = r'''set -e
/builds/Linux/hopeenv/bin/python --version
TESTER=$(command -v dfrotz || command -v frotz || true)
test -n "$TESTER"
'''
    _exec(binary, command)
    return 0


def run_ifplayer(title: str, *, solutions: bool = False) -> int:
    """Run the ordinary ifplayer command inside the canonical Linux guest."""
    _require_supported_host()
    solution_arg = " --solutions" if solutions else ""
    if platform.system() == "Linux":
        repo = _repo_root(); py = _builds_root() / "Linux/hopeenv/bin/python"
        env = os.environ.copy(); env["PYTHONPATH"] = str(repo / "CinterForgeServer") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        return run_process([str(py), "-m", "cinter.ifserver.engine.ifplayer", title, "--no-browser"] + (["--solutions"] if solutions else []), cwd=repo, env=env, hide_window=False).returncode
    binary = _container()
    _ensure_system(binary)
    _ensure_container(binary)
    command = (
        f"cd {shlex.quote(GUEST_REPO)} && "
        "export PYTHONPATH=/workspace/CinterForgeServer${PYTHONPATH:+:$PYTHONPATH}; "
        f"/builds/Linux/hopeenv/bin/python -m cinter.ifserver.engine.ifplayer {shlex.quote(title)} --no-browser{solution_arg}"
    )
    return _exec(binary, command, check=False).returncode


def run_minecraft() -> int:
    """Validate the staged Linux Bedrock server without starting a world."""
    _require_supported_host()
    if platform.system() == "Linux":
        server = _find_bedrock_server()
        if server is None:
            raise RuntimeError("Linux Bedrock server missing from Builds/CraftMaster/Server")
        _verify_bedrock_binary(server)
        print(f"[ifplayer-linux] Bedrock executable verified: {server}", flush=True)
        return 0
    binary = _container()
    _ensure_system(binary)
    _ensure_container(binary)
    command = r'''set -e
SERVER=/builds/CraftMaster/Server/Linux/Server/bedrock_server
test -n "$SERVER"
test -x "$SERVER"
# Validate ELF64, little-endian, x86-64 (e_machine 0x003e).
HEADER=$(od -An -tx1 -N20 "$SERVER" | tr -d ' \n')
case "$HEADER" in
  7f454c460201????????????????????????3e00) ;;
  *) echo "Bedrock server is not a Linux x86-64 ELF executable: $SERVER" >&2; exit 1 ;;
esac
printf '[ifplayer-linux] Bedrock executable verified: %s\n' "$SERVER"
'''
    return _exec(binary, command, check=False).returncode


def reset() -> int:
    _require_supported_host()
    if platform.system() == "Linux":
        # Native Linux has no container to remove.  Reset only Linux-generated
        # runtime products and leave source/stories untouched.
        shutil.rmtree(_builds_root() / "Linux", ignore_errors=True)
        return 0
    binary = _container()
    if _container_exists(binary):
        _run([binary, "rm", "--force", CONTAINER_NAME])
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="CinterForge canonical Linux runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    setup_parser = sub.add_parser("setup")
    setup_parser.add_argument("--cuda", action="store_true", help="Use NVIDIA CUDA 12.1 PyTorch wheels on native Linux")
    sub.add_parser("verify")
    sub.add_parser("reset")
    minecraft = sub.add_parser("minecraft")
    minecraft.add_argument("action", choices=("test",), nargs="?", default="test")
    run = sub.add_parser("run")
    run.add_argument("title", choices=("cca", "zork1", "zork2", "zork3"))
    run.add_argument("--solutions", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "setup": return setup(cuda=args.cuda)
    if args.command == "verify": return verify()
    if args.command == "reset": return reset()
    if args.command == "minecraft": return run_minecraft()
    if args.command == "run": return run_ifplayer(args.title, solutions=args.solutions)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
