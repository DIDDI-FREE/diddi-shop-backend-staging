import ipaddress

from fastapi import Request


def _is_internal(host: str | None) -> bool:
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def client_ip(request: Request) -> str:
    """The visitor's address. Behind our reverse proxy every request comes from the proxy itself, so the real
    address is read from ``X-Real-IP``, which the proxy sets (never appended to) and which is trusted only when the
    request really comes from the internal network: a caller reaching us directly cannot choose its own address."""
    peer = request.client.host if request.client else None
    real = request.headers.get("x-real-ip", "").strip()
    if _is_internal(peer) and real:
        try:
            return str(ipaddress.ip_address(real))
        except ValueError:
            pass
    return peer or "unknown"
