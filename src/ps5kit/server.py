"""Local HTTP server that PS5 BGFT streams PKGs from.

BGFT needs Range, Content-Length, Accept-Ranges and application/octet-stream.
"""

import contextlib
import errno
import functools
import http.server
import os
import re
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

from ps5kit import ExitCode, Ps5kitError, ui

_RANGE = re.compile(r"bytes=(\d*)-(\d*)")
_CHUNK = 1 << 20

Resolve = Callable[[str], Path | None]
Sent = Callable[[str, int, int], None]


class Coverage:
    """How much of a file went out; the console asks again for a range that broke."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._stops: dict[int, int] = {}
        self._lock = threading.Lock()

    def add(self, start: int, stop: int) -> None:
        with self._lock:
            self._stops[start] = max(self._stops.get(start, 0), stop)

    def pct(self) -> float:
        with self._lock:
            spans = sorted(self._stops.items())
        total = reached = 0
        for start, stop in spans:
            total += max(stop - max(start, reached), 0)
            reached = max(reached, stop)
        return 100 * total / max(self._size, 1)


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """One RFC 7233 range, inclusive; an end past EOF is clamped, not refused.

    None means no header (send everything); ValueError means answer 416.
    """
    if not header:
        return None
    match = _RANGE.fullmatch(header.strip())
    if match is None or match[1] == match[2] == "":
        raise ValueError(f"malformed range: {header!r}")
    first, last = match[1], match[2]
    end = size - 1
    if first:
        start = int(first)
        if last:
            end = min(int(last), end)
    else:
        start = max(size - int(last), 0)
    if start > end:
        raise ValueError(f"unsatisfiable range: {header!r}")
    return start, end


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def __init__(
        self, *args: Any, resolve: Resolve, trace: Callable[[str], None], sent: Sent
    ) -> None:
        self.resolve = resolve
        self.trace = trace
        self.sent = sent
        super().__init__(*args)

    def handle(self) -> None:
        """A client that resets mid-transfer is routine and must not dump a traceback."""
        with contextlib.suppress(ConnectionError):
            super().handle()

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        path = getattr(self, "path", "-")
        line = f"{self.client_address[0]} {self.command} {path} -> {int(code)}"
        self.trace(ui.safe(line))

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        self._serve(send_body=True)

    def do_HEAD(self) -> None:
        self._serve(send_body=False)

    def _serve(self, *, send_body: bool) -> None:
        path = self.path.partition("?")[0]
        target = self.resolve(path)
        if target is None or not target.is_file():
            self.send_error(404)
            return
        with target.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            try:
                span = parse_range(self.headers.get("Range"), size)
            except ValueError:
                self._send_head(416, 0, f"bytes */{size}")
                return
            start, end = span or (0, size - 1)
            remaining = end - start + 1
            if span:
                self._send_head(206, remaining, f"bytes {start}-{end}/{size}")
            else:
                self._send_head(200, remaining)
            if not send_body:
                return
            handle.seek(start)
            while remaining > 0 and (chunk := handle.read(min(_CHUNK, remaining))):
                self.wfile.write(chunk)
                remaining -= len(chunk)
                self.sent(path, start, handle.tell())

    def _send_head(
        self, status: int, length: int, content_range: str | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        if content_range:
            self.send_header("Content-Range", content_range)
        self.send_header("Content-Length", str(length))
        self.send_header("Connection", "keep-alive")
        self.end_headers()


def make_server(
    bind: str,
    port: int,
    resolve: Resolve,
    *,
    trace: Callable[[str], None],
    sent: Sent = lambda path, start, stop: None,
) -> http.server.ThreadingHTTPServer:
    """BGFT appends `?product=&serverIpAddr=&r=`, so resolve sees the path alone.

    `sent` gets the path, the start of the range and where it is now, chunk by chunk.
    """
    handler = functools.partial(_RangeHandler, resolve=resolve, trace=trace, sent=sent)
    try:
        return http.server.ThreadingHTTPServer((bind, port), handler)
    except OSError as err:
        if err.errno != errno.EADDRINUSE:
            raise
        raise Ps5kitError(
            f"port {port} is in use",
            ExitCode.PORT_IN_USE,
            next_step=(
                "find out what uses the port; if it is another install, wait for it"
            ),
        ) from err


@contextlib.contextmanager
def serving(server: http.server.ThreadingHTTPServer) -> Iterator[None]:
    """Daemon threads, so Ctrl-C ends the process even in the middle of a request.

    The body already decided the outcome, so Ctrl-C during the shutdown only hurries it.
    """
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        with contextlib.suppress(KeyboardInterrupt):
            server.shutdown()
        server.server_close()


def wait_for_interrupt() -> None:
    """Never returns: SIGINT surfaces here as KeyboardInterrupt."""
    threading.Event().wait()


def lan_warning(bind: str, interfaces: Sequence[str]) -> str | None:
    """A wildcard bind on a multi-homed host leaves open which address the PS5 uses."""
    if bind != "0.0.0.0" or len(interfaces) < 2:
        return None
    return (
        f"binding 0.0.0.0 with {len(interfaces)} LAN interfaces "
        f"({', '.join(interfaces)}); the PS5 may reach you via any of them"
    )
