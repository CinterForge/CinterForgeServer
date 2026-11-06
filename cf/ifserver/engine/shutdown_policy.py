"""IFPlayer control-plane shutdown authorization.

Story runtimes are supervisor-owned. Browser/page lifecycle code must never be
able to terminate them: leaving IFPlayer, changing CinterForge modes, replacing
an embedded document, or losing a UI connection are presentation events only.
The ``/quit`` route accepts only explicit lifecycle intents: supervisor
replacement and the IFPlayer UI's dedicated operator Quit action. Ordinary page
unload/navigation has no shutdown path. ``/operator-shutdown`` remains a rejected
compatibility route so stale presentation code fails closed.
"""
from __future__ import annotations


def authorize_shutdown_request(
    path: str,
    intent: str,
    supplied_token: str,
    expected_operator_token: str,
) -> tuple[bool, int, str]:
    """Return ``(authorized, http_status, reason)`` for a shutdown request."""
    route = str(path or "")
    normalized_intent = str(intent or "").strip().casefold()
    if route == "/quit":
        if normalized_intent == "supervisor-replace":
            return True, 200, "supervisor-replace"
        if normalized_intent == "operator-quit":
            return True, 200, "operator-quit"
        return False, 409, "browser-quit-rejected"
    if route == "/operator-shutdown":
        # Deliberately ignore any browser-visible capability.  A browser page is
        # not a process supervisor and must not own the lifetime of Player,
        # Agatha, or the specialist story runtimes.
        return False, 409, "browser-shutdown-rejected"
    return False, 404, "not-a-shutdown-route"
