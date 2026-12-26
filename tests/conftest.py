"""Typer colors its help on GitHub Actions, and reads the switch when it is imported."""

import itertools
import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Autouse so no test can read or overwrite the real user config and cache."""
    home = tmp_path / "home"
    config_home = home / ".config"
    config_home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    return home


@pytest.fixture
def fake_tty(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Call it inside the test: capsys swaps sys.stdout again after fixture setup."""

    def patch(*, stderr: bool = False, columns: int = 80) -> None:
        monkeypatch.setenv("TERM", "xterm")
        monkeypatch.setenv("COLUMNS", str(columns))
        monkeypatch.setenv("LINES", "24")
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
        if stderr:
            monkeypatch.setattr(sys.stderr, "isatty", lambda: True)

    return patch


@pytest.fixture
def fake_forge(tmp_path: Path) -> Callable[..., Path]:
    numbers = itertools.count()

    def make(stdout: str = "", exit_code: int = 0, stderr: str = "") -> Path:
        script = tmp_path / f"fake-forge-{next(numbers)}"
        script.write_text(
            "#!/bin/sh\n"
            f"printf '%s' {shlex.quote(stdout)}\n"
            f"printf '%s' {shlex.quote(stderr)} >&2\n"
            f"exit {exit_code}\n"
        )
        script.chmod(0o755)
        return script

    return make


@pytest.fixture
def suite_transport() -> Callable[
    [dict[str, list[str]]], tuple[httpx.MockTransport, list[httpx.Request]]
]:
    """Each `cmd` pops its replies in order; an unknown or drained `cmd` gets a 404."""

    def make(
        replies: dict[str, list[str]],
    ) -> tuple[httpx.MockTransport, list[httpx.Request]]:
        queues = {cmd: iter(bodies) for cmd, bodies in replies.items()}
        seen: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            body = next(queues.get(request.url.params.get("cmd"), iter(())), None)
            if body is None:
                return httpx.Response(404)
            return httpx.Response(200, text=body)

        return httpx.MockTransport(handle), seen

    return make
