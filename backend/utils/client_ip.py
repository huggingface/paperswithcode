"""Resolve a request IP without trusting caller-supplied forwarding headers."""

import ipaddress

from fastapi import Request


def get_client_ip(request: Request) -> str | None:
    peer = request.client.host if request.client else None
    if not peer:
        return None
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return None
    candidate = peer
    if peer_ip.is_loopback:
        forwarded = request.headers.get("X-Real-IP")
        if forwarded:
            candidate = forwarded.strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _trusted_proxy_header(request: Request, name: str) -> str | None:
    if request.client and request.client.host:
        try:
            if not ipaddress.ip_address(request.client.host).is_loopback:
                return None
        except ValueError:
            return None
    value = (request.headers.get(name) or "").strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def get_rate_limit_client(request: Request) -> str | None:
    return _trusted_proxy_header(request, "X-PwC-Client-Addr") or get_proxied_client_ip(
        request
    )


def get_proxied_client_ip(request: Request) -> str | None:
    """Like ``get_client_ip``, but also resolves requests on the unix socket.

    Production nginx reaches uvicorn over a unix socket, where ``request.client``
    is empty; only the local nginx can connect there and it sets ``X-Real-IP``.
    """
    if request.client and request.client.host:
        return get_client_ip(request)
    forwarded = (request.headers.get("X-Real-IP") or "").strip()
    try:
        return str(ipaddress.ip_address(forwarded))
    except ValueError:
        return None
