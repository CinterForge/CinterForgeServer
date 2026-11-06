#!/usr/bin/python3

import os
import sys

# ------------------------------------------------------------
# Ensure UTF-8 safe stdout/stderr (macOS + smart quotes safe)
# ------------------------------------------------------------
def ensure_utf8_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ------------------------------------------------------------
# Robust logger (never truncates, never crashes)
# ------------------------------------------------------------
def print_log(log_statement):
    ensure_utf8_stdout()

    try:
        s = str(log_statement)
    except Exception:
        s = repr(log_statement)

    if not s.endswith("\n"):
        s += "\n"

    try:
        sys.stdout.write(s)
        sys.stdout.flush()
    except UnicodeEncodeError:
        # Absolute fallback (should not happen now, but safe)
        sys.stdout.buffer.write(s.encode("utf-8", errors="replace"))
        sys.stdout.buffer.flush()


