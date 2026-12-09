"""Shared existing Chromium/Edge selection for offline browser rendering."""
import os
import sys
from pathlib import Path


def launch_browser(playwright):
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

