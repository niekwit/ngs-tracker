"""Protection against requests from other websites and from other computers."""

import hmac
import ipaddress
import os
from urllib.parse import urlsplit

from flask import Response, abort, request

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _is_loopback(address: str | None) -> bool:
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return address == "localhost"
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _from_other_site() -> bool:
    """True if a browser sent this request on behalf of another website.

    Browsers add these headers themselves; a page cannot change them. Requests
    without them come from scripts, which cannot abuse someone's browser.
    """
    fetch_site = request.headers.get("Sec-Fetch-Site")
    if fetch_site:
        return fetch_site not in ("same-origin", "none")
    origin = request.headers.get("Origin")
    if origin is None:
        return False
    return urlsplit(origin).netloc.lower() != request.host.lower()


def _password() -> str:
    return os.environ.get("NGS_PASSWORD", "")


def _signed_in() -> bool:
    auth = request.authorization
    given = (auth.password or "") if auth and auth.type == "basic" else ""
    return hmac.compare_digest(given.encode(), _password().encode())


def may_see_api_key() -> bool:
    """True on the server itself, or for someone who gave the password."""
    # With a password set, no request gets here without it
    return bool(_password()) or _is_loopback(request.remote_addr)


def exposure_warning(host: str) -> str:
    """A warning to show at startup if anyone on the network has access."""
    if _password() or _is_loopback(host):
        return ""
    return (
        f"WARNING: listening on {host} without a password. Anyone who can reach this "
        "computer can view, change and delete all data. Set NGS_PASSWORD to prevent this."
    )


def register(app):
    @app.before_request
    def protect():
        # The API has its own key, which other websites and computers don't have
        if request.path.startswith("/api/"):
            return
        if _password() and not _signed_in():
            return Response(
                "Password required.",
                401,
                {"WWW-Authenticate": 'Basic realm="NGS Tracker", charset="UTF-8"'},
            )
        if request.method not in _SAFE_METHODS and _from_other_site():
            abort(403, "This request came from another website and was blocked.")
