"""A PS5 on loopback that takes any payload and installs any PKG in 26 polls."""

import contextlib
import http.server
import itertools
import socket
import threading
import urllib.parse
import urllib.request
from collections.abc import Iterator

DONE = "DONE:UP0000-PPSA00000_00-PS5KITFIXTURE000"
REPLIES = {"launchgame": "Launched PPSA00000 (app_id=7)", "shell": "ok"}


class _Suite(http.server.BaseHTTPRequestHandler):
    statuses: Iterator[str] = itertools.repeat("IDLE")

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        body = self._reply(query["cmd"][0], query.get("arg", [""])[0]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reply(self, command: str, argument: str) -> str:
        if command == "installstatus":
            return next(_Suite.statuses)
        if command == "install":
            first_byte = {"Range": "bytes=0-0"}
            request = urllib.request.Request(argument, headers=first_byte)
            with urllib.request.urlopen(request) as response:
                response.read()
            progress = (f"PROGRESS:transferring: {pct}" for pct in range(3, 100, 4))
            _Suite.statuses = itertools.chain(progress, itertools.repeat(DONE))
            return "STARTED"
        return REPLIES.get(command, "")


def _discard(server: socket.socket) -> None:
    while True:
        connection, _ = server.accept()
        with connection, contextlib.suppress(OSError):
            while connection.recv(65536):
                pass


def serve() -> None:
    for port in (9021, 9113):
        sink = socket.create_server(("127.0.0.1", port))
        threading.Thread(target=_discard, args=(sink,), daemon=True).start()
    suite = http.server.ThreadingHTTPServer(("127.0.0.1", 17382), _Suite)
    threading.Thread(target=suite.serve_forever, daemon=True).start()
