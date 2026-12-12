"""Test-suite network guard blocking non-loopback sockets and DNS resolution."""
import asyncio.selector_events
import errno
import ipaddress
import socket
from typing import Any, List, Optional

try:
    from asyncio.proactor_events import BaseProactorEventLoop
except ImportError:
    BaseProactorEventLoop = None  # type: ignore[assignment,misc]


class NetworkBlockedError(ConnectionError):
    """Raised when a test attempts a non-loopback network connection or DNS lookup."""


BLOCKED: List[str] = []
_INSTALLED = False

_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_sendto = socket.socket.sendto
_orig_getaddrinfo = socket.getaddrinfo
_orig_selector_sock_connect = asyncio.selector_events.BaseSelectorEventLoop.sock_connect
_orig_proactor_sock_connect = (
    BaseProactorEventLoop.sock_connect if BaseProactorEventLoop is not None else None
)


def consume_blocked() -> List[str]:
    """Return a copy of recorded blocked attempts and clear the list."""
    items = list(BLOCKED)
    BLOCKED.clear()
    return items


def _strip_ip_host(host: str) -> str:
    cleaned = host.strip("[]")
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    return cleaned


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(_strip_ip_host(host))
        return True
    except ValueError:
        return False


def _is_allowed_host(host: Any) -> bool:
    if host is None or host == "":
        return True
    if not isinstance(host, str):
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(_strip_ip_host(host)).is_loopback
    except ValueError:
        return False


def _check(family: int, address: Any) -> None:
    if hasattr(socket, "AF_UNIX") and family == socket.AF_UNIX:
        return
    if (
        family in (socket.AF_INET, socket.AF_INET6)
        and isinstance(address, tuple)
        and len(address) >= 2
    ):
        host = address[0]
        port = address[1]
        if not _is_allowed_host(host):
            BLOCKED.append(f"{host}:{port}")
            raise NetworkBlockedError(f"blocked non-loopback connection to {host}:{port}")


def _guarded_connect(self: socket.socket, address: Any) -> Any:
    _check(self.family, address)
    return _orig_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> int:
    try:
        _check(self.family, address)
    except NetworkBlockedError:
        return errno.ECONNREFUSED
    return _orig_connect_ex(self, address)


def _guarded_sendto(self: socket.socket, data: Any, *args: Any) -> int:
    if args:
        _check(self.family, args[-1])
    return _orig_sendto(self, data, *args)


def _guarded_getaddrinfo(
    host: Any,
    port: Any,
    family: int = 0,
    type: int = 0,
    proto: int = 0,
    flags: int = 0,
) -> Any:
    host_str: Optional[str]
    if isinstance(host, (bytes, bytearray)):
        host_str = host.decode("ascii", "replace")
    else:
        host_str = host

    is_non_loopback_name = (
        not isinstance(host_str, str)
        or (host_str.lower() != "localhost" and not _is_ip_literal(host_str))
    )
    if host_str is not None and host_str != "" and is_non_loopback_name:
        BLOCKED.append(f"{host_str}:{port}")
        raise NetworkBlockedError(f"blocked non-loopback connection to {host_str}:{port}")

    return _orig_getaddrinfo(host, port, family, type, proto, flags)


async def _guarded_selector_sock_connect(self: Any, sock: socket.socket, address: Any) -> Any:
    _check(sock.family, address)
    return await _orig_selector_sock_connect(self, sock, address)


async def _guarded_proactor_sock_connect(self: Any, sock: socket.socket, address: Any) -> Any:
    _check(sock.family, address)
    assert _orig_proactor_sock_connect is not None
    return await _orig_proactor_sock_connect(self, sock, address)


def install() -> None:
    """Idempotently install non-loopback socket and DNS resolution guards."""
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True

    socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
    socket.socket.sendto = _guarded_sendto  # type: ignore[method-assign]
    socket.getaddrinfo = _guarded_getaddrinfo
    asyncio.selector_events.BaseSelectorEventLoop.sock_connect = _guarded_selector_sock_connect  # type: ignore[method-assign]
    if BaseProactorEventLoop is not None and _orig_proactor_sock_connect is not None:
        BaseProactorEventLoop.sock_connect = _guarded_proactor_sock_connect  # type: ignore[method-assign]
