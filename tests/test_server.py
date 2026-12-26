import http.client
import os
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest

from ps5kit import ExitCode, Ps5kitError, install, server, sidecar

CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
DATA = bytes(range(256)) * 4
FIXTURE = Path(__file__).parent / "fixtures" / "tiny.pkg.zip"


@contextmanager
def running(
    routes: dict[str, Path], trace: Callable[[str], None] = lambda _: None
) -> Iterator[int]:
    httpd = server.make_server("127.0.0.1", 0, routes.get, trace=trace)
    with server.serving(httpd):
        yield httpd.server_address[1]


def fetch(
    port: int, path: str, byte_range: str | None = None, method: str = "GET"
) -> tuple[int, http.client.HTTPMessage, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, headers={"Range": byte_range} if byte_range else {})
        reply = conn.getresponse()
        return reply.status, reply.headers, reply.read()
    finally:
        conn.close()


@pytest.fixture
def port(tmp_path: Path) -> Iterator[int]:
    pkg = tmp_path / "a.pkg"
    pkg.write_bytes(DATA)
    with running({f"/{CID}.pkg": pkg}) as number:
        yield number


def test_head_reports_length(port: int):
    status, headers, body = fetch(port, f"/{CID}.pkg", method="HEAD")
    assert status == 200
    assert headers["Content-Length"] == str(len(DATA))
    assert headers["Accept-Ranges"] == "bytes"
    assert headers["Content-Type"] == "application/octet-stream"
    assert body == b""


def test_range_returns_206(port: int):
    status, headers, body = fetch(port, f"/{CID}.pkg", "bytes=10-19")
    assert status == 206
    assert headers["Content-Range"] == f"bytes 10-19/{len(DATA)}"
    assert body == DATA[10:20]


def test_open_and_suffix_ranges(port: int):
    for header, tail in (("bytes=100-", DATA[100:]), ("bytes=-16", DATA[-16:])):
        status, _, body = fetch(port, f"/{CID}.pkg", header)
        assert (status, body) == (206, tail)


def test_end_past_eof_is_clamped(port: int):
    status, headers, body = fetch(port, f"/{CID}.pkg", "bytes=10-99999")
    assert status == 206
    assert headers["Content-Range"] == f"bytes 10-{len(DATA) - 1}/{len(DATA)}"
    assert body == DATA[10:]


def test_start_past_eof_is_416(port: int):
    status, headers, body = fetch(port, f"/{CID}.pkg", f"bytes={len(DATA)}-")
    assert status == 416
    assert headers["Content-Range"] == f"bytes */{len(DATA)}"
    assert body == b""


@pytest.mark.parametrize(
    "header", ["bytes=", "bytes=-", "bytes=-0", "bytes=20-10", "bytes=0-1,3-4", "x=1-"]
)
def test_unsatisfiable_and_malformed_ranges_raise(header: str):
    with pytest.raises(ValueError):
        server.parse_range(header, 100)


def test_absent_range_means_whole_file():
    assert server.parse_range(None, 100) is None
    assert server.parse_range("", 100) is None
    assert server.parse_range("bytes=-500", 100) == (0, 99)


def test_query_string_ignored(port: int):
    query = "?product=028F&serverIpAddr=1.2.3.4&r=00000001"
    status, _, _ = fetch(port, f"/{CID}.pkg{query}", "bytes=0-1")
    assert status == 206


def test_crc_and_pkg_multiplexed(tmp_path: Path):
    routes = {}
    for name in ("ONE.pkg", "ONE.crc", "TWO.pkg", "TWO.crc"):
        (tmp_path / name).write_bytes(name.encode())
        routes[f"/{name}"] = tmp_path / name
    with running(routes) as port:
        for path in routes:
            assert fetch(port, path)[2] == path[1:].encode()


@pytest.mark.parametrize("path", ["/x", "/../etc/passwd", "/%2e%2e/etc/passwd"])
def test_unregistered_and_traversal_paths_404(port: int, path: str):
    assert fetch(port, path)[0] == 404


def test_keep_alive_reuses_connection(port: int):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    sockets = []
    for start in (0, 10):
        conn.request(
            "GET", f"/{CID}.pkg", headers={"Range": f"bytes={start}-{start + 9}"}
        )
        reply = conn.getresponse()
        assert (reply.status, reply.read()) == (206, DATA[start : start + 10])
        sockets.append(conn.sock)
    conn.close()
    assert sockets[0] is not None and sockets[0] is sockets[1]


def test_eight_concurrent_ranges(port: int):
    def one(index: int) -> bool:
        start = index * 100
        body = fetch(port, f"/{CID}.pkg", f"bytes={start}-{start + 99}")[2]
        return body == DATA[start : start + 100]

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(one, range(8)))


def test_offset_above_4gib(tmp_path: Path):
    big = tmp_path / "big.pkg"
    with big.open("wb") as handle:
        handle.truncate(5 * 1024**3)
        handle.seek(4_500_000_000)
        handle.write(b"MARKER")
    with running({"/big.pkg": big}) as port:
        status, headers, body = fetch(port, "/big.pkg", "bytes=4500000000-4500000005")
    assert (status, body) == (206, b"MARKER")
    assert headers["Content-Range"] == f"bytes 4500000000-4500000005/{5 * 1024**3}"


def test_port_in_use_14():
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        taken = holder.getsockname()[1]
        with pytest.raises(Ps5kitError, match=f"port {taken} is in use") as caught:
            server.make_server("127.0.0.1", taken, {}.get, trace=print)
    assert caught.value.code == ExitCode.PORT_IN_USE


def test_other_bind_errors_are_not_wrapped():
    with pytest.raises(OSError):
        server.make_server("203.0.113.1", 0, {}.get, trace=print)


def test_sent_bytes_are_reported_per_range(tmp_path: Path):
    pkg = tmp_path / "a.pkg"
    pkg.write_bytes(DATA)
    seen: list[tuple[str, int, int]] = []
    httpd = server.make_server(
        "127.0.0.1",
        0,
        {"/a.pkg": pkg}.get,
        trace=lambda _: None,
        sent=lambda *args: seen.append(args),
    )
    with server.serving(httpd):
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1])
        for method, headers in (
            ("GET", {"Range": "bytes=10-19"}),
            ("GET", {}),
            ("HEAD", {}),
        ):
            conn.request(method, "/a.pkg?r=1", headers=headers)
            conn.getresponse().read()
        conn.close()
    assert seen == [("/a.pkg", 10, 20), ("/a.pkg", 0, len(DATA))]


def test_long_range_is_reported_while_it_goes_out(tmp_path: Path):
    pkg = tmp_path / "a.pkg"
    pkg.write_bytes(bytes(server._CHUNK * 2 + 5))
    seen: list[int] = []
    httpd = server.make_server(
        "127.0.0.1",
        0,
        {"/a.pkg": pkg}.get,
        trace=lambda _: None,
        sent=lambda path, start, stop: seen.append(stop),
    )
    with server.serving(httpd):
        fetch(httpd.server_address[1], "/a.pkg")
        fetch(httpd.server_address[1], "/a.pkg", method="HEAD")
    assert seen == [server._CHUNK, server._CHUNK * 2, server._CHUNK * 2 + 5]


@pytest.mark.parametrize(
    ("spans", "pct"),
    [
        ([], 0),
        ([(0, 50)], 25),
        ([(0, 50), (0, 100)], 50),
        ([(100, 150), (0, 50)], 50),
        ([(0, 100), (50, 150)], 75),
        ([(0, 200), (50, 60)], 100),
        ([(0, 100), (0, 20)], 50),
    ],
)
def test_coverage_counts_each_byte_once(spans: list[tuple[int, int]], pct: int):
    coverage = server.Coverage(200)
    for span in spans:
        coverage.add(*span)
    assert coverage.pct() == pct


def test_request_line_logged(tmp_path: Path):
    lines: list[str] = []
    with running({}, lines.append) as port:
        fetch(port, "/missing[bold].pkg")
    assert lines == [r"127.0.0.1 GET /missing\[bold].pkg -> 404"]


def test_stop_returns_with_idle_keepalive_connection(tmp_path: Path):
    pkg = tmp_path / "a.pkg"
    pkg.write_bytes(DATA)
    with running({"/a.pkg": pkg}) as port:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/a.pkg")
        conn.getresponse().read()
        started = time.monotonic()
    assert time.monotonic() - started < 2
    conn.close()


@pytest.mark.parametrize(
    ("bind", "interfaces", "warns"),
    [
        ("0.0.0.0", ["eth0", "wlan0"], True),
        ("0.0.0.0", ["eth0"], False),
        ("192.168.0.2", ["eth0", "wlan0"], False),
    ],
)
def test_lan_warning_only_for_wildcard_bind_with_two_interfaces(
    bind: str, interfaces: list[str], warns: bool
):
    warning = server.lan_warning(bind, interfaces)
    assert (warning is not None) == warns
    if warning is not None:
        assert "0.0.0.0" in warning and "eth0, wlan0" in warning


def test_wait_for_interrupt_raises_on_sigint():
    timer = threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGINT))
    started = time.monotonic()
    timer.start()
    with pytest.raises(KeyboardInterrupt):
        server.wait_for_interrupt()
    assert time.monotonic() - started < 2


def test_server_routes_crc_path(tmp_path: Path):
    crc = sidecar.extract_crc(FIXTURE, CID, tmp_path / "cache")
    assert crc is not None
    routes = install.stage_pkg(tmp_path / "staging", FIXTURE, CID, crc)
    with running(routes) as port:
        assert fetch(port, f"/{CID}.crc")[2] == crc.read_bytes()
        assert fetch(port, f"/{CID}.pkg")[2] == FIXTURE.read_bytes()


def test_interrupt_during_shutdown_does_not_undo_a_finished_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    httpd = server.make_server("127.0.0.1", 0, {}.get, trace=lambda _: None)
    closed: list[bool] = []
    monkeypatch.setattr(httpd, "shutdown", Mock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(httpd, "server_close", lambda: closed.append(True))

    with server.serving(httpd):
        pass

    assert closed == [True]


def test_interrupt_inside_the_body_still_propagates() -> None:
    httpd = server.make_server("127.0.0.1", 0, {}.get, trace=lambda _: None)
    with pytest.raises(KeyboardInterrupt), server.serving(httpd):
        raise KeyboardInterrupt
