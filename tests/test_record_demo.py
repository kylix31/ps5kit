import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

DEMO = Path(__file__).parents[1] / "scripts" / "demo"
RECORDER = DEMO / "record.py"
CAST = (
    '{"version": 2, "width": 76, "height": 21}\n'
    '[11.8, "o", "  51%\\r\\ntransferring"]\n'
)
GOOD = (
    "<svg><style>@keyframes q{}</style>"
    "<rect fill='#0d1117'/><text>INSTALLED</text></svg>"
)

Recorded = tuple[subprocess.CompletedProcess[str], Path]


@pytest.fixture
def record(tmp_path: Path) -> Callable[..., Recorded]:
    """Runs the recorder with shell scripts posing as the two real tools."""
    tools = tmp_path / "tools"
    tools.mkdir()

    def tool(name: str, body: str) -> None:
        script = tools / name
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)

    def run(
        svg: str = GOOD,
        *,
        missing: str = "",
        converter_exit: int = 0,
        env: dict[str, str] | None = None,
    ) -> Recorded:
        last = "for last; do :; done; printf %s"
        tool(
            "asciinema",
            f"env > {shlex.quote(str(tmp_path / 'env'))}\n"
            f'{last} {shlex.quote(CAST)} > "$last"',
        )
        tool(
            "svg-term",
            'while [ "$1" != --out ]; do shift; done\n'
            f'printf %s {shlex.quote(svg)} > "$2"\nexit {converter_exit}',
        )
        if missing:
            (tools / missing).unlink()
        path = str(tools) if missing else f"{tools}:/usr/bin:/bin"
        out = tmp_path / "demo.svg"
        out.write_text("old")
        result = subprocess.run(
            [sys.executable, str(RECORDER), "--out", str(out)],
            env={**os.environ, **(env or {}), "PATH": path},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return result, out

    return run


def test_recording_stops_halfway_for_people_who_avoid_motion(
    record: Callable[..., Recorded],
) -> None:
    result, out = record()

    assert result.returncode == 0, result.stderr
    svg = out.read_text()
    assert "prefers-reduced-motion:reduce" in svg
    assert "animation-delay:-11.8s!important" in svg
    assert [path.name for path in out.parent.glob("demo*")] == ["demo.svg"]


@pytest.mark.parametrize(
    ("svg", "message"),
    [
        (GOOD.replace("#0d1117", "#282d35"), "theme"),
        (GOOD.replace("INSTALLED", ""), "incomplete"),
        (GOOD.replace("INSTALLED", "INSTALLED /home/someone/a.pkg"), "private"),
        (GOOD.replace("INSTALLED", "INSTALLED 192.168.0.9"), "private"),
    ],
)
def test_bad_recording_leaves_the_current_demo(
    record: Callable[..., Recorded], svg: str, message: str
) -> None:
    result, out = record(svg)

    assert (result.returncode, out.read_text()) == (1, "old")
    assert message in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("missing", ["asciinema", "svg-term"])
def test_missing_tool_is_named(record: Callable[..., Recorded], missing: str) -> None:
    result, out = record(missing=missing)

    assert (result.returncode, out.read_text()) == (1, "old")
    assert f"{missing} is not installed" in result.stderr


def test_failed_tool_leaves_the_current_demo(record: Callable[..., Recorded]) -> None:
    result, out = record(converter_exit=3)

    assert (result.returncode, out.read_text()) == (1, "old")
    assert "svg-term" in result.stderr
    assert "Traceback" not in result.stderr


def test_recording_never_sees_the_real_home(
    record: Callable[..., Recorded], tmp_path: Path
) -> None:
    """The real config names a real console, and the session runs `bootstrap`."""
    names = ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME")
    real = tmp_path / "real"

    result, _ = record(env={name: str(real) for name in names})

    assert result.returncode == 0, result.stderr
    seen = (tmp_path / "env").read_text()
    assert str(real) not in seen
    assert set(names) <= {line.split("=", 1)[0] for line in seen.splitlines()}


@pytest.mark.parametrize("settings", ['[ps5]\nhost = "192.0.2.1"\n', ""])
def test_fast_clock_refuses_a_real_console(tmp_path: Path, settings: str) -> None:
    """Run by hand, the session would send kstuff to the console in the user's config."""
    config = tmp_path / "ps5kit" / "config.toml"
    config.parent.mkdir()
    config.write_text(settings)

    result = subprocess.run(
        [sys.executable, str(DEMO / "fast_cli.py"), "1", "--help"],
        env={**os.environ, "HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 1
    assert "127.0.0.1" in result.stderr
    assert result.stdout == ""
