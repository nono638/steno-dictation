"""Certificates are checked by Windows itself (2026-12-24).

A new Windows starts with only a few root certificates and fetches the others when something
asks Windows to check a site. Python's ``ssl`` doesn't ask: it copies what the store holds at
that moment. So on a clean PC, ``urllib`` failed with "unable to get local issuer
certificate" for RunPod, so nobody could rent a GPU there (seen in Windows Sandbox, 0.16.0).
``httpx`` brings its own list (certifi) and worked there, but fails where antivirus or a
company proxy inspects HTTPS with a certificate only Windows knows.

``truststore`` asks Windows, and falls back to certifi's list where a library gave one, so both
kinds of computer work.
"""

import logging
import ssl

log = logging.getLogger("steno")


def use_windows_certificates() -> bool:
    """From now on every TLS connection of this process is checked by Windows. False if that
    can't be set up (an engine's environment has no ``truststore``): Python's own check stays."""
    try:
        import truststore

        truststore.inject_into_ssl()
        return True
    except Exception as e:  # noqa: BLE001 - never a reason not to start
        log.debug("Windows' certificate check isn't available: %r", e)
        return False


def client_context() -> ssl.SSLContext:
    """For ``urllib``: Windows' check, then certifi's list, for a network that lets Windows
    fetch no root certificates."""
    context = ssl.create_default_context()
    try:
        import certifi

        context.load_verify_locations(certifi.where())
    except (ImportError, OSError) as e:  # Windows' certificates alone, then
        log.debug("certifi's certificates aren't available: %r", e)
    return context
