"""HTTP client for the PS5 Suite web bridge.

The Suite answers HTTP 200 even when a command fails, so success is judged from the body.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote

import httpx

from ps5kit import ExitCode, Ps5kitError, ui

_MAX_ARG_BYTES = 255
_PROGRESS = re.compile(r"PROGRESS:(.*):\s*(-?\d+)")
_HEX = re.compile(r"0x[0-9A-Fa-f]{1,8}")
_LAUNCHED = re.compile(r"Launched \S+ \(app_id=(\d+)\)")


@dataclass(frozen=True)
class InstallStatus:
    state: Literal["idle", "progress", "done", "error", "other"]
    raw: str
    stage: str | None = None
    pct: int | None = None
    content_id: str | None = None
    code: int | None = None


def parse_install_status(raw: str) -> InstallStatus:
    raw = raw.rstrip()
    if progress := _PROGRESS.fullmatch(raw):
        stage, pct = progress[1].strip(), int(progress[2])
        return InstallStatus("progress", raw, stage=stage, pct=pct)
    if raw.startswith("DONE:"):
        content_id = raw.removeprefix("DONE:").strip()
        return InstallStatus("done", raw, content_id=content_id)
    if raw.startswith("ERROR:"):
        found = _HEX.search(raw)
        return InstallStatus("error", raw, code=int(found[0], 16) if found else None)
    return InstallStatus("idle" if raw == "IDLE" else "other", raw)


def build_url(host: str, cmd: str, arg: str | None = None, *, port: int = 17382) -> str:
    """The Suite reads at most 255 encoded bytes of `arg` and silently drops the rest."""
    url = f"http://{host}:{port}/api?cmd={cmd}"
    if arg is None:
        return url
    try:
        encoded = quote(arg, safe="")
    except UnicodeEncodeError as err:
        message = "argument contains invalid utf-8 bytes"
        raise Ps5kitError(message, ExitCode.GENERIC) from err
    if len(encoded) > _MAX_ARG_BYTES:
        raise Ps5kitError(
            f"argument too long for the Suite ({len(encoded)} encoded bytes, "
            f"limit {_MAX_ARG_BYTES}): {arg!r}"
        )
    return f"{url}&arg={encoded}"


class SuiteClient:
    def __init__(
        self,
        host: str,
        *,
        trace: Callable[[str], None] = ui.trace,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._host = host
        self.trace = trace
        self._http = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=5.0),
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    def info(self) -> str:
        return self._get(build_url(self._host, "info"))

    def apps(self) -> str:
        return self._get(build_url(self._host, "apps"))

    def games(self) -> str:
        return self._get(build_url(self._host, "games"))

    def install(self, url: str) -> str:
        return self._get(build_url(self._host, "install", url))

    def install_status(self) -> InstallStatus:
        url = build_url(self._host, "installstatus")
        return parse_install_status(self._get(url))

    def launch_game(self, title_id: str) -> int:
        url = build_url(self._host, "launchgame", title_id)
        body = self._get(url)
        launched = _LAUNCHED.match(body)
        if launched is None:
            raise Ps5kitError(f"launch failed: {url} replied {body!r}")
        if "closed running game" in body[launched.end() :]:
            ui.warn("the Suite closed the running game")
        return int(launched[1])

    def shell(self, command: str) -> str:
        return self._request(build_url(self._host, "shell", command))

    def _get(self, url: str) -> str:
        return self._request(url).rstrip()

    def _request(self, url: str) -> str:
        try:
            response = self._http.get(url)
        except (httpx.TransportError, httpx.InvalidURL) as exc:
            failure = f"{type(exc).__name__}: {exc}"
            self.trace(ui.safe(f"GET {url} -> {failure}"))
            message = f"network error on GET {url}: {failure}"
            raise Ps5kitError(
                message, ExitCode.NETWORK, next_step="ps5kit status"
            ) from exc
        self.trace(ui.safe(f"GET {url} -> {response.status_code}"))
        if not response.is_success:
            raise Ps5kitError(
                f"suite returned {response.status_code} for {url}: {response.text!r}"
            )
        return response.text
