from collections.abc import Callable

import httpx
import pytest

from ps5kit import ExitCode, Ps5kitError
from ps5kit.suite import InstallStatus, SuiteClient, build_url, parse_install_status

SuiteTransport = Callable[
    [dict[str, list[str]]], tuple[httpx.MockTransport, list[httpx.Request]]
]

HOST = "10.0.0.2"
API = f"http://{HOST}:17382/api"
LAUNCHED = "Launched PPSA00000 (app_id=7) — closed running game"


def client(
    transport: httpx.BaseTransport, trace: Callable[[str], None] = lambda _: None
) -> SuiteClient:
    return SuiteClient(HOST, trace=trace, transport=transport)


def refusing(message: str) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(message, request=request)

    return httpx.MockTransport(handle)


def answering(status: int, body: str) -> httpx.MockTransport:
    return httpx.MockTransport(lambda _: httpx.Response(status, text=body))


def test_build_url_encodes_install_arg() -> None:
    url = build_url(HOST, "install", "http://10.0.0.3:18995/A.pkg")
    assert url == f"{API}?cmd=install&arg=http%3A%2F%2F10.0.0.3%3A18995%2FA.pkg"


def test_build_url_encodes_shell_metacharacters() -> None:
    query = build_url(HOST, "shell", "ls /data && echo a+b").split("?", 1)[1]
    assert "%20" in query and "%26" in query and "%2B" in query
    assert " " not in query
    assert query.count("&") == 1


def test_build_url_rejects_arg_the_suite_would_truncate() -> None:
    assert build_url(HOST, "shell", "a" * 255).endswith("a" * 255)
    with pytest.raises(Ps5kitError) as caught:
        build_url(HOST, "shell", "a" * 256)
    assert caught.value.code == ExitCode.GENERIC


def test_build_url_rejects_lone_surrogate() -> None:
    with pytest.raises(Ps5kitError, match="invalid utf-8") as caught:
        build_url("h", "shell", "\udcff")
    assert caught.value.code == ExitCode.GENERIC


@pytest.mark.parametrize(
    ("cmd", "call", "reply"),
    [
        ("info", lambda suite: suite.info(), "ok"),
        ("apps", lambda suite: suite.apps(), "ok"),
        ("games", lambda suite: suite.games(), "ok"),
        ("install", lambda suite: suite.install("http://h/A.pkg"), "STARTED"),
        ("installstatus", lambda suite: suite.install_status(), "IDLE"),
        ("launchgame", lambda suite: suite.launch_game("PPSA00000"), LAUNCHED),
        ("shell", lambda suite: suite.shell("pwd"), "ok"),
    ],
)
def test_every_cmd_uses_get(
    suite_transport: SuiteTransport,
    cmd: str,
    call: Callable[[SuiteClient], object],
    reply: str,
) -> None:
    transport, seen = suite_transport({cmd: [reply]})
    call(client(transport))
    [request] = seen
    assert request.method == "GET"
    assert (request.url.host, request.url.port) == (HOST, 17382)
    assert request.url.path == "/api"
    assert request.url.params["cmd"] == cmd


def test_info_apps_games_return_stripped_bodies(
    suite_transport: SuiteTransport,
) -> None:
    transport, _ = suite_transport(
        {
            "info": ["ok 14.20\n"],
            "apps": ["a\nb\r\n"],
            "games": ["g "],
        }
    )
    suite = client(transport)
    assert suite.info() == "ok 14.20"
    assert suite.apps() == "a\nb"
    assert suite.games() == "g"


def test_shell_returns_raw_body() -> None:
    assert client(answering(200, "[red]x\n")).shell("ls") == "[red]x\n"


def test_install_returns_started(suite_transport: SuiteTransport) -> None:
    transport, seen = suite_transport({"install": ["STARTED"]})
    assert client(transport).install("http://h/A.pkg") == "STARTED"
    assert seen[0].url.params["arg"] == "http://h/A.pkg"


@pytest.mark.parametrize(
    ("raw", "stage", "pct"),
    [
        ("PROGRESS:transferring:42\n", "transferring", 42),
        ("PROGRESS:install task accepted:0", "install task accepted", 0),
        ("PROGRESS:a:b:7", "a:b", 7),
    ],
)
def test_parse_progress(raw: str, stage: str, pct: int) -> None:
    status = parse_install_status(raw)
    assert (status.state, status.stage, status.pct) == ("progress", stage, pct)


def test_parse_terminal_and_idle() -> None:
    content_id = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
    done = parse_install_status(f"DONE:{content_id}")
    assert (done.state, done.content_id) == ("done", content_id)

    raw = "ERROR:0x80EE0001:error|src=digital|"
    assert parse_install_status(raw) == InstallStatus("error", raw, code=0x80EE0001)

    busy = parse_install_status("ERROR:install already running")
    assert (busy.state, busy.code) == ("error", None)

    assert parse_install_status("IDLE").state == "idle"
    for unknown in ("", "garbage", "PROGRESS:transferring:x"):
        assert parse_install_status(unknown).state == "other"


@pytest.mark.parametrize(
    "raw", ["idle", "queued", "canceled", "\ufffd\x00\x1b", "STARTED", "PROGRESS:5"]
)
def test_parse_install_status_unknown_prefix_is_other(raw: str) -> None:
    assert parse_install_status(raw).state == "other"


def test_install_status_parses_reply_body(suite_transport: SuiteTransport) -> None:
    transport, _ = suite_transport({"installstatus": ["PROGRESS:transferring:9\n"]})
    assert client(transport).install_status().pct == 9


def test_launch_game_parses_app_id(suite_transport: SuiteTransport) -> None:
    transport, _ = suite_transport({"launchgame": [LAUNCHED]})
    assert client(transport).launch_game("PPSA00000") == 7


@pytest.mark.parametrize("body", ["Launch failed. fg_user=0x0", "oops"])
def test_launch_game_failure_raises_generic(
    suite_transport: SuiteTransport, body: str
) -> None:
    transport, _ = suite_transport({"launchgame": [body]})
    with pytest.raises(Ps5kitError) as caught:
        client(transport).launch_game("PPSA00000")
    assert caught.value.code == ExitCode.GENERIC
    assert f"{API}?cmd=launchgame&arg=PPSA00000" in str(caught.value)
    assert body in str(caught.value)


def test_connect_error_maps_to_12() -> None:
    with pytest.raises(Ps5kitError) as caught:
        client(refusing("[Errno 111] Connection refused")).info()
    assert caught.value.code == ExitCode.NETWORK
    assert "ConnectError" in str(caught.value)
    assert "Errno 111" in str(caught.value)
    assert f"{API}?cmd=info" in str(caught.value)


def test_invalid_host_maps_to_12() -> None:
    suite = SuiteClient("host:abc", trace=lambda _: None)
    with pytest.raises(Ps5kitError) as caught:
        suite.info()
    assert caught.value.code == ExitCode.NETWORK
    assert "InvalidURL" in str(caught.value)


@pytest.mark.parametrize("status", [302, 404, 500])
def test_non_2xx_maps_to_1_with_raw_body(status: int) -> None:
    with pytest.raises(Ps5kitError) as caught:
        client(answering(status, "boom")).info()
    assert caught.value.code == ExitCode.GENERIC
    assert "boom" in str(caught.value)
    assert f"{API}?cmd=info" in str(caught.value)


def test_request_is_traced() -> None:
    lines: list[str] = []
    client(answering(200, "ok"), lines.append).info()
    assert lines == [f"GET {API}?cmd=info -> 200"]


def test_transport_error_trace_is_safe() -> None:
    lines: list[str] = []
    with pytest.raises(Ps5kitError):
        client(refusing("\x1b[31m[red]boom"), lines.append).info()
    assert lines == [f"GET {API}?cmd=info -> ConnectError: \\[red]boom"]
