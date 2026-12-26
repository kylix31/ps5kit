import httpx
import pytest
from typer.testing import CliRunner

from ps5kit import cli
from ps5kit.suite import SuiteClient

runner = CliRunner()

HOST = "10.0.0.2"


def mock_suite(monkeypatch: pytest.MonkeyPatch, body: str | None) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if body is None:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, text=body)

    monkeypatch.setattr(
        cli,
        "make_suite",
        lambda cfg: SuiteClient(
            cli.config.require_host(cfg), transport=httpx.MockTransport(reply)
        ),
    )


@pytest.mark.parametrize(
    ("tail", "warning"),
    [("", ""), (" — closed running game", "the Suite closed the running game\n")],
)
def test_launch_prints_app_id(monkeypatch: pytest.MonkeyPatch, tail: str, warning: str):
    mock_suite(monkeypatch, f"Launched PPSA00000 (app_id=7){tail}")
    result = runner.invoke(cli.app, ["launch", "PPSA00000", "--host", HOST])
    assert result.exit_code == 0
    assert result.stdout == "7\n"
    assert result.stderr.endswith(warning)
    assert ("closed" in result.stderr) == bool(tail)


def test_launch_failure_exit_1(monkeypatch: pytest.MonkeyPatch):
    mock_suite(monkeypatch, "Launch failed. ...")
    result = runner.invoke(cli.app, ["launch", "PPSA00000", "--host", HOST])
    assert result.exit_code == 1
    assert "/api?cmd=launchgame&arg=PPSA00000" in result.stderr
    assert "Launch failed. ..." in result.stderr


@pytest.mark.parametrize("body", ["[red]x\n", "\x1b[31mred\x1b[0m\n"])
def test_shell_prints_raw_body(monkeypatch: pytest.MonkeyPatch, body: str):
    mock_suite(monkeypatch, body)
    result = runner.invoke(cli.app, ["shell", "ls", "--host", HOST])
    assert result.exit_code == 0
    assert result.stdout_bytes == body.encode()


def test_shell_non_utf8_command_exit_1(monkeypatch: pytest.MonkeyPatch):
    mock_suite(monkeypatch, "ok")
    result = runner.invoke(cli.app, ["shell", "ls \udcff", "--host", HOST])
    assert result.exit_code == 1
    assert "invalid utf-8" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("argv", [("launch", "PPSA00000"), ("shell", "ls")])
def test_launch_shell_network_12_and_no_host_20(
    monkeypatch: pytest.MonkeyPatch, argv: tuple[str, str]
):
    mock_suite(monkeypatch, None)
    assert runner.invoke(cli.app, [*argv, "--host", HOST]).exit_code == 12
    result = runner.invoke(cli.app, list(argv))
    assert result.exit_code == 20
    assert "ps5kit config set ps5.host" in result.stderr
