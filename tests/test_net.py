import socket
import subprocess
import threading
from unittest.mock import Mock

import pytest

from ps5kit import ExitCode, Ps5kitError, net

REPLY = (
    b"HTTP/1.1 200 Ok\r\n"
    b"host-type:PS5\r\n"
    b"system-version:14200000\r\n"
    b"device-discovery-protocol-version:00030010\r\n"
)


def test_ddp_probe_against_local_udp_server() -> None:
    received: list[bytes] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        server.settimeout(2.0)

        def answer() -> None:
            data, peer = server.recvfrom(4096)
            received.append(data)
            server.sendto(REPLY, peer)

        thread = threading.Thread(target=answer)
        thread.start()
        info = net.ddp_probe("127.0.0.1", server.getsockname()[1], timeout=1.0)
        thread.join()

    assert received[0].startswith(b"SRCH * HTTP/1.1")
    assert b"device-discovery-protocol-version:00030010" in received[0]
    assert info == net.DdpInfo(
        status_line="HTTP/1.1 200 Ok",
        firmware="14.20",
        host_type="PS5",
        raw=REPLY.decode(),
    )


@pytest.mark.parametrize(
    "data",
    [b"", b"HTTP/1.1 620 Server Standby\r\n", b"x\r\nsystem-version:14\r\nnoise"],
)
def test_parse_ddp_missing_fields(data: bytes) -> None:
    info = net.parse_ddp(data)

    assert info.firmware is None
    assert info.host_type is None


def test_parse_ddp_accepts_bare_newlines() -> None:
    info = net.parse_ddp(REPLY.replace(b"\r\n", b"\n"))

    assert (info.host_type, info.firmware) == ("PS5", "14.20")


def test_ddp_timeout_returns_none() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as silent:
        silent.bind(("127.0.0.1", 0))

        assert net.ddp_probe("127.0.0.1", silent.getsockname()[1], timeout=0.05) is None


def test_tcp_open_true_then_false() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]

        assert net.tcp_open("127.0.0.1", port, timeout=1.0) is True

    assert net.tcp_open("127.0.0.1", port, timeout=1.0) is False


def test_ping_argv_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    spy = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr("ps5kit.net.subprocess.run", spy)

    assert net.ping("10.0.0.2") is True
    assert spy.call_args.args[0] == ["ping", "-c", "1", "10.0.0.2"]
    assert spy.call_args.kwargs["timeout"] == 2.0

    spy.return_value = subprocess.CompletedProcess([], 1)
    assert net.ping("10.0.0.2") is False
    for failure in (subprocess.TimeoutExpired("ping", 2.0), FileNotFoundError()):
        spy.side_effect = failure
        assert net.ping("10.0.0.2") is False


def test_local_ip_for_loopback() -> None:
    assert net.local_ip_for("127.0.0.1") == "127.0.0.1"


def test_local_ip_for_unresolvable_host_is_network_error() -> None:
    with pytest.raises(Ps5kitError) as caught:
        net.local_ip_for("ps5.invalid")

    assert caught.value.code is ExitCode.NETWORK


def test_lan_interfaces_filters_virtual() -> None:
    names = [
        "lo",
        "eth0",
        "wlan0",
        "docker0",
        "veth1",
        "br-ab",
        "tailscale0",
        "utun3",
        "awdl0",
        "llw0",
        "bridge0",
        "virbr0",
        "wg0",
        "podman0",
        "en0",
        "en1",
        "en2",
        "en7",
    ]

    assert net.lan_interfaces(names) == ["eth0", "wlan0", "en0", "en1"]


def test_lan_interfaces_enumerates_system(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "ps5kit.net.socket.if_nameindex", lambda: [(1, "lo"), (2, "enp5s0")]
    )

    assert net.lan_interfaces() == ["enp5s0"]
