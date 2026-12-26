import shutil
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
import typer

from ps5kit import cli, net
from ps5kit.suite import SuiteClient

HOST = "10.0.0.2"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def workstation(
    tmp_path: Path, fake_forge: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A console that answers everything, and a forge that accepts any PKG."""

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="Launched PPSA00000 (app_id=7)")

    monkeypatch.setattr(net, "ping", lambda *args, **kwargs: True)
    monkeypatch.setattr(net, "tcp_open", lambda *args, **kwargs: True)
    monkeypatch.setattr(net, "ddp_probe", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        cli,
        "make_suite",
        lambda cfg: SuiteClient(HOST, transport=httpx.MockTransport(reply)),
    )
    forge = fake_forge(stdout=(FIXTURES / "inspect_clean.json").read_text())
    shutil.move(forge, tmp_path / "ps5-dump-forge")
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "a.pkg").write_bytes(b"pkg")
    monkeypatch.chdir(tmp_path)


def test_verbose_is_offered_where_there_is_something_to_show() -> None:
    commands = typer.main.get_command(cli.app).commands
    offered = {
        name
        for name, command in commands.items()
        if any("--verbose" in param.opts for param in command.params)
    }
    assert offered == {
        "status",
        "bootstrap",
        "inspect",
        "install",
        "launch",
        "recover",
        "shell",
    }


@pytest.mark.parametrize(
    ("on_terminal", "flags", "shown"),
    [(True, [], False), (True, ["--verbose"], True), (False, [], True)],
)
@pytest.mark.parametrize(
    ("args", "line"),
    [
        (["status", "--host", HOST], "suite info: "),
        (["status", "--host", HOST], "GET http://"),
        (["launch", "PPSA00000", "--host", HOST], "GET http://"),
        (["shell", "ls", "--host", HOST], "GET http://"),
        (["inspect", "a.pkg"], "ps5-dump-forge inspect a.pkg -> 0"),
    ],
)
@pytest.mark.usefixtures("workstation")
def test_one_shot_commands_hide_their_technical_lines(
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    line: str,
    on_terminal: bool,
    flags: list[str],
    shown: bool,
) -> None:
    fake_tty(stderr=on_terminal)

    cli.app([*args, *flags], standalone_mode=False)

    captured = capsys.readouterr()
    assert (line in captured.err) == shown
    assert captured.out != ""
