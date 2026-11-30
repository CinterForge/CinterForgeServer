#!/usr/bin/env python3
"""stdio adapter for CinterForge's browser-native JavaScript Z-machine.

This intentionally runs the same ES-module Z-machine shipped by IFPlayer in a
real Chromium/Edge page.  It is a maintenance transport only; Node is not a
Z-machine host or a required executable.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[3]
SERVER_ROOT = SCRIPT_DIR.parents[2]
if str(SERVER_ROOT) not in sys.path: sys.path.insert(0, str(SERVER_ROOT))
from cf.ifserver.engine.build_layout import if_browser_code_root

IFPLAYER_ROOT = if_browser_code_root(REPO_ROOT) / "IFPlayer"


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--story", required=True)
    parser.add_argument("--random-seed", type=int, default=1)
    parser.add_argument("--restore-snapshot", default="")
    parser.add_argument("--checkpoint-path", default="")
    return parser.parse_args()


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: object) -> None:
        return


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


def _launch_browser(playwright):
    # Use an installed browser when available; fall back to Playwright's
    # Chromium only when the environment already provides it.
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return playwright.chromium.launch(headless=True, executable_path=str(candidate))
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
        for candidate in candidates:
            if candidate.is_file():
                return playwright.chromium.launch(headless=True, executable_path=str(candidate))
    else:
        for candidate in (Path("/usr/bin/chromium"), Path("/usr/bin/chromium-browser"), Path("/usr/bin/google-chrome")):
            if candidate.is_file():
                return playwright.chromium.launch(headless=True, executable_path=str(candidate), args=["--no-sandbox"])
    return playwright.chromium.launch(headless=True)


def main() -> int:
    args = _args()
    story_path = Path(args.story).resolve()
    if not story_path.is_file():
        raise RuntimeError(f"Z-machine story is missing: {story_path}")
    if args.restore_snapshot or args.checkpoint_path:
        raise RuntimeError(
            "browser JavaScript Z-machine replay checkpoint transport is not implemented; "
            "do not substitute another interpreter"
        )

    runtime_module = IFPLAYER_ROOT / "Runtime" / "Engine" / "Session" / "CinterZMachineRuntime.js"
    if not runtime_module.is_file():
        raise RuntimeError(f"IFPlayer JavaScript Z-machine runtime is missing: {runtime_module}")

    handler = lambda *a, **kw: _QuietHandler(*a, directory=str(IFPLAYER_ROOT), **kw)
    server = _Server(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    try:
        with sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/ifplayer.html", wait_until="domcontentloaded")
            story_bytes = list(story_path.read_bytes())
            startup = page.evaluate(
                """async ({bytes, name, seed}) => {
                    await import('/Runtime/Engine/Session/CinterZMachineRuntime.js');
                    const host = new window.CIFBrowserHost({
                        zmachineBaseUrl: '/Runtime/Libs/ZMachine/dist/'
                    });
                    const runtime = new window.CinterZMachineRuntime(new Uint8Array(bytes), {
                        storyFileName: name,
                        randomSeed: seed,
                        host
                    });
                    await runtime.start();
                    window.__cinterMaintenanceZMachine = runtime;
                    return runtime.startupOutput || '';
                }""",
                {"bytes": story_bytes, "name": story_path.name, "seed": max(1, args.random_seed)},
            )
            if startup:
                sys.stdout.write(str(startup))
                if not str(startup).endswith("\n"):
                    sys.stdout.write("\n")
            sys.stdout.write("> ")
            sys.stdout.flush()

            for line in sys.stdin:
                command = line.rstrip("\r\n")
                result = page.evaluate(
                    """async command => {
                        const runtime = window.__cinterMaintenanceZMachine;
                        if (!runtime) throw new Error('maintenance Z-machine runtime is not initialized');
                        try {
                            const response = await runtime.command(command);
                            return {response: response || '', ended: !!runtime.ended};
                        } catch (error) {
                            if (runtime.ended) return {response: '', ended: true};
                            throw error;
                        }
                    }""",
                    command,
                )
                response = str(result.get("response") or "")
                if response:
                    sys.stdout.write(response)
                    if not response.endswith("\n"):
                        sys.stdout.write("\n")
                if result.get("ended"):
                    sys.stdout.flush()
                    break
                sys.stdout.write("> ")
                sys.stdout.flush()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
