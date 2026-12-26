import json
import time

import httpx
import pytest
from typer.testing import CliRunner

from ps5kit import cli, config, net
from ps5kit.cli import status as status_module
from ps5kit.suite import SuiteClient

runner = CliRunner()

HOST = "10.0.0.2"
INFO = "FW: 14.20 kstuff build"
KEYS = [
    "host",
    "ddp",
    "firmware",
    "ping",
    "elfldr_9021",
    "suite_9113",
    "suite_http",
    "info",
    "install",
]
IDLE = {
    "state": "idle",
    "raw": "IDLE",
    "stage": None,
    "pct": None,
    "content_id": None,
    "code": None,
}
DDP = net.DdpInfo("HTTP/1.1 200 Ok", "14.20", "PS5", "HTTP/1.1 200 Ok\n")


def mock_probes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ping: bool = True,
    tcp: bool = True,
    ddp: net.DdpInfo | None = DDP,
    info: str | None = INFO,
    install: str | None = "IDLE",
    delay: float = 0.0,
) -> list[str]:
    """Returns the Suite commands as they arrive; `install=None` answers 404."""
    seen: list[str] = []

    def slow(value):
        def probe(*args, **kwargs):
            time.sleep(delay)
            return value

        return probe

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params["cmd"])
        time.sleep(delay)
        if info is None:
            raise httpx.ConnectError("refused", request=request)
        if seen[-1] == "info":
            return httpx.Response(200, text=info)
        if install is None:
            return httpx.Response(404)
        return httpx.Response(200, text=install)

    monkeypatch.setattr(net, "ping", slow(ping))
    monkeypatch.setattr(net, "tcp_open", slow(tcp))
    monkeypatch.setattr(net, "ddp_probe", slow(ddp))
    monkeypatch.setattr(
        cli,
        "make_suite",
        lambda cfg: SuiteClient(cfg.host, transport=httpx.MockTransport(reply)),
    )
    return seen


def status(*args: str):
    return runner.invoke(cli.app, ["status", *args])


def test_status_ok_json(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch)
    result = status("--host", HOST, "--json")
    assert result.exit_code == 0
    assert json.loads(result.stdout) == dict(
        zip(
            KEYS,
            [HOST, "HTTP/1.1 200 Ok", "14.20", True, True, True, True, INFO, IDLE],
            strict=True,
        )
    )


@pytest.mark.parametrize("failure", [{"ping": False}, {"info": None}])
def test_status_exit_12(monkeypatch: pytest.MonkeyPatch, failure: dict):
    mock_probes(monkeypatch, **failure)
    result = status("--host", HOST)
    assert result.exit_code == 12
    assert f"host: {HOST}" in result.stdout


def test_status_suite_failure_reports_exception_class(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, info=None)
    result = status("--host", HOST, "--json")
    report = json.loads(result.stdout)
    assert report["suite_http"] is False
    assert "ConnectError" in report["info"]


def test_status_elfldr_down_still_0(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, tcp=False, ddp=None)
    result = status("--host", HOST)
    assert result.exit_code == 0
    assert "elfldr_9021: False" in result.stdout
    assert "ddp: -" in result.stdout


def test_status_no_host_exit_20():
    result = status()
    assert result.exit_code == 20
    assert "ps5kit config set ps5.host" in result.output


def test_status_empty_host_exit_20():
    assert status("--host", "").exit_code == 20


def test_status_unencodable_host_exits_20_without_traceback():
    result = status("--host", "a..b")
    assert result.exit_code == 20
    assert "invalid value for ps5.host: 'a..b'" in result.output
    assert "Traceback" not in result.output


def test_status_uses_host_from_config(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, ping=False)
    config.set_value("ps5.host", "203.0.113.99")
    result = status()
    assert result.exit_code == 12
    assert "host: 203.0.113.99" in result.stdout


def test_status_save_persists_host(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch)
    assert status("--host", "10.0.0.9", "--save").exit_code == 0
    assert config.load().host == "10.0.0.9"


def test_status_plain_table_lists_firmware_and_raw_info(
    monkeypatch: pytest.MonkeyPatch,
):
    mock_probes(monkeypatch)
    result = status("--host", HOST)
    assert result.exit_code == 0
    assert "firmware: 14.20" in result.stdout
    assert f"info: {INFO}" in result.stdout


def test_status_safe_strips_suite_reply(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, info="\x1b[31m[red]ok 14.20")
    result = status("--host", HOST)
    assert "info: [red]ok 14.20" in result.stdout
    assert "\x1b" not in result.output


def test_status_passes_timeout_to_probes(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch)
    seen: list[float] = []
    monkeypatch.setattr(net, "ping", lambda host, timeout: seen.append(timeout) or True)
    assert status("--host", HOST, "--timeout", "0.5").exit_code == 0
    assert seen == [0.5]


def test_status_probes_run_in_parallel(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, delay=0.3)
    started = time.monotonic()
    result = status("--host", HOST)
    assert result.exit_code == 0
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(
    ("raw", "state", "row"),
    [
        ("PROGRESS:transferring:47", "progress", "transferring 47%"),
        ("DONE:UP0000-PPSA00000_00-X", "done", "done UP0000-PPSA00000_00-X"),
        ("ERROR:0x80EE0002:timed out", "error", "ERROR:0x80EE0002:timed out"),
        ("IDLE", "idle", "idle"),
        ("\x1b[31m[red]new", "other", "[red]new"),
    ],
)
def test_status_shows_the_install(
    monkeypatch: pytest.MonkeyPatch, raw: str, state: str, row: str
):
    mock_probes(monkeypatch, install=raw)
    report = json.loads(status("--host", HOST, "--json").stdout)
    assert (report["install"]["state"], report["install"]["raw"]) == (state, raw)
    assert f"install: {row}\n" in status("--host", HOST).stdout


def test_unreadable_install_state_is_null_and_not_a_failure(
    monkeypatch: pytest.MonkeyPatch,
):
    mock_probes(monkeypatch, install=None)
    result = status("--host", HOST, "--json")
    assert (result.exit_code, json.loads(result.stdout)["install"]) == (0, None)
    assert "install: -" in status("--host", HOST).stdout


def test_suite_that_is_down_is_asked_only_once(monkeypatch: pytest.MonkeyPatch):
    seen = mock_probes(monkeypatch, info=None)
    result = status("--host", HOST, "--json")
    assert (json.loads(result.stdout)["install"], seen) == (None, ["info"])


NOTHING = {
    "ping": False,
    "elfldr_9021": False,
    "suite_9113": False,
    "suite_http": False,
    "ddp": None,
}
OFF = "check that the console is on and that ps5.host is its address"
NO_PING = "the Suite is up; this computer cannot ping the console"
SUITE_DOWN = (
    "if an install is running, let it end; otherwise close any open game and run "
    "ps5kit bootstrap (it can crash the console)"
)
ELNINO = "run elnino on the PS5, then ps5kit bootstrap"


@pytest.mark.parametrize(
    ("probes", "step"),
    [
        ({}, OFF),
        ({"ddp": "HTTP/1.1 620 Server Standby"}, OFF),
        ({"suite_http": True}, NO_PING),
        ({"ping": True, "elfldr_9021": True}, SUITE_DOWN),
        ({"elfldr_9021": True}, SUITE_DOWN),
        ({"ping": True}, ELNINO),
        ({"ddp": "HTTP/1.1 200 Ok"}, ELNINO),
        ({"ping": True, "suite_http": True}, None),
    ],
)
def test_next_step(probes: dict[str, object], step: str | None):
    assert status_module.next_step(NOTHING | probes) == step


def test_step_goes_to_stderr_and_stdout_stays_json(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch, info=None)
    result = status("--host", HOST, "--json")
    assert result.exit_code == 12
    assert json.loads(result.stdout)["suite_http"] is False
    assert result.stderr.splitlines()[-1] == f"next: {SUITE_DOWN}"


def test_healthy_console_has_no_step(monkeypatch: pytest.MonkeyPatch):
    mock_probes(monkeypatch)
    assert "next:" not in status("--host", HOST).stderr
