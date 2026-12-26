import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ps5kit import cli, config, effects, job, ui
from ps5kit.cli import convert

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def forge_on_path(
    tmp_path: Path,
    fake_forge: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., None]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")

    def install(stdout: str, exit_code: int = 0, stderr: str = "") -> None:
        script = fake_forge(stdout=stdout, exit_code=exit_code, stderr=stderr)
        shutil.move(script, bin_dir / "ps5-dump-forge")

    return install


def _events() -> str:
    return (FIXTURES / "convert_events.jsonl").read_text()


def _convert(*args: str) -> Any:
    return CliRunner().invoke(cli.app, ["convert", "dump", "-o", "out.pkg", *args])


def test_convert_ok_exit_0(forge_on_path: Callable[..., None]) -> None:
    forge_on_path(_events())
    result = _convert()
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        "scan: 0%",
        "compress: 24%",
        "compress: 72%",
        "write: 97%",
        "verify: 100%",
    ]
    assert "fpkg: compressing the image" in result.stderr


def test_convert_failure_exit_30(forge_on_path: Callable[..., None]) -> None:
    forge_on_path('{"kind":"done","result":{"Err":"disk full"}}\n', exit_code=1)
    result = _convert()
    assert result.exit_code == 30
    assert "convert failed (exit 1): disk full" in result.stderr


def test_convert_bad_kraken_exits_2(
    forge_on_path: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    forge_on_path(_events())
    spawned: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(a))
    result = _convert("--kraken", "turbo")
    assert result.exit_code == 2
    assert "kraken" in result.output
    assert spawned == []


@pytest.mark.parametrize("threads", ["0", "-1"])
def test_convert_bad_threads_exits_2(
    forge_on_path: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    threads: str,
) -> None:
    forge_on_path(_events())
    spawned: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: spawned.append(a))
    result = _convert("--threads", threads)
    assert result.exit_code == 2
    assert "threads" in result.output
    assert spawned == []


def test_convert_ctrl_c_130(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The child signals its parent while the parent is blocked reading stdout."""
    script = tmp_path / "ps5-dump-forge"
    script.write_text("#!/bin/sh\nkill -INT $PPID\nexec sleep 20\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert _convert().exit_code == 130


def test_convert_needs_no_ps5_host(forge_on_path: Callable[..., None]) -> None:
    forge_on_path(_events())
    assert _convert("--kraken", "stored", "--threads", "2").exit_code == 0
    assert config.load().host is None


def test_convert_receipt_on_a_terminal(
    tmp_path: Path,
    forge_on_path: Callable[..., None],
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    forge_on_path(_events())
    out = tmp_path / "my game.pkg"
    out.write_bytes(bytes(3 * 1024**2))

    cli.app(["convert", "dump", "-o", str(out)], standalone_mode=False)

    screen = ui.strip(capsys.readouterr().out)
    assert "=>" in screen
    assert f"CONVERTED  {out}\n  3.0 MiB in 0 s\n" in screen
    assert f"  next: ps5kit install '{out}'\n" in screen


def test_convert_failure_receipt_on_a_terminal(
    tmp_path: Path,
    forge_on_path: Callable[..., None],
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    forge_on_path(
        '{"kind":"progress","stage":"compress","done":1,"total":4}\n'
        '{"kind":"done","result":{"Err":"disk full"}}\n',
        exit_code=1,
    )

    with pytest.raises(SystemExit) as caught:
        cli.app(["convert", "dump", "-o", "out.pkg"], standalone_mode=False)

    assert caught.value.code == 30
    captured = capsys.readouterr()
    assert "STOPPED AT 25%  out.pkg" in captured.out
    assert "  convert failed (exit 1): disk full\n" in captured.out
    assert captured.err == ""


def test_convert_celebrates_with_fireworks(
    forge_on_path: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []

    def spy(*args: Any, **kwargs: Any) -> job.Job:
        seen.append(kwargs["celebrate"])
        return job.Job(*args, **kwargs)

    monkeypatch.setattr(convert, "Job", spy)
    forge_on_path(_events())

    assert _convert().exit_code == 0
    assert seen == [effects.fireworks]


def test_convert_shows_what_the_forge_writes_to_stderr_above_the_ship(
    forge_on_path: Callable[..., None],
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    forge_on_path(
        '{"kind":"progress","stage":"compress","done":1,"total":4}\n',
        exit_code=3,
        stderr="fpkg: disk full",
    )

    with pytest.raises(SystemExit):
        cli.app(["convert", "dump", "-o", "out.pkg"], standalone_mode=False)

    captured = capsys.readouterr()
    assert "fpkg: disk full\n" in ui.strip(captured.out + captured.err)
