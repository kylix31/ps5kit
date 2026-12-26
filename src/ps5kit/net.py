"""Network probes against the PS5 and the local LAN.

shortcut: lan_interfaces is a name-prefix plus en2-en9 heuristic good only for a warning;
a multicast probe would be cleaner but needs sudo.
"""

import socket
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass

from ps5kit import ExitCode, Ps5kitError

_DDP_SEARCH = b"SRCH * HTTP/1.1\r\ndevice-discovery-protocol-version:00030010\r\n\r\n"
_VIRTUAL_PREFIXES = (
    *("lo", "docker", "br-", "veth", "tailscale", "zt", "tun", "tap"),
    *("utun", "awdl", "llw", "bridge", "gif", "stf", "anpi", "ap1"),
    *("virbr", "wg", "podman", "cni"),
)
_SECONDARY_EN = frozenset(f"en{index}" for index in range(2, 10))


@dataclass(frozen=True)
class DdpInfo:
    status_line: str
    firmware: str | None
    host_type: str | None
    raw: str


def local_ip_for(host: str) -> str:
    """A UDP connect only selects the route, so nothing is sent to the host."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, 9))
            address: str = sock.getsockname()[0]
    except OSError as err:
        raise Ps5kitError(f"no route to {host}: {err}", ExitCode.NETWORK) from err
    return address


def lan_interfaces(names: Sequence[str] | None = None) -> list[str]:
    if names is None:
        names = [name for _, name in socket.if_nameindex()]
    return [
        name
        for name in names
        if not name.startswith(_VIRTUAL_PREFIXES) and name not in _SECONDARY_EN
    ]


def ping(host: str, timeout: float = 2.0) -> bool:
    try:
        result = subprocess.run(
            ["ping", "-c", "1", host],
            check=False,
            timeout=timeout,
            capture_output=True,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False
    return result.returncode == 0


def tcp_open(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def parse_ddp(data: bytes) -> DdpInfo:
    """Accepts bare LF as well as CRLF; system-version 14200000 means firmware 14.20."""
    raw = data.decode("utf-8", errors="replace")
    lines = [line for line in raw.splitlines() if line]
    headers = {
        key.strip(): value.strip()
        for key, sep, value in (line.partition(":") for line in lines[1:])
        if sep
    }
    version = headers.get("system-version", "")
    valid = len(version) == 8 and version.isdecimal()
    return DdpInfo(
        status_line=lines[0] if lines else "",
        firmware=f"{version[:2]}.{version[2:4]}" if valid else None,
        host_type="PS5" if headers.get("host-type") == "PS5" else None,
        raw=raw,
    )


def ddp_probe(host: str, port: int = 9302, timeout: float = 2.0) -> DdpInfo | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(_DDP_SEARCH, (host, port))
            data = sock.recv(4096)
    except OSError:
        return None
    return parse_ddp(data)
