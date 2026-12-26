import contextlib
import errno
import hashlib
import itertools
import os
import socket
import tempfile
import zipfile
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from ps5kit import ExitCode, Ps5kitError, config, effects, net, server, ui
from ps5kit.forge import Inspection
from ps5kit.install import InstallOptions, error_hint, install_chain
from ps5kit.suite import SuiteClient

SuiteTransport = Callable[
    [dict[str, list[str]]], tuple[httpx.MockTransport, list[httpx.Request]]
]
Hook = Callable[[httpx.Request], None]

FIXTURE = Path(__file__).parent / "fixtures" / "tiny.pkg.zip"
CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
CID2 = "UP0000-PPSA00000_00-PS5KITFIXTURE002"
CID3 = "UP0000-PPSA00000_00-PS5KITFIXTURE003"
OTHER_DONE = "DONE:UP0000-PPSA00000_00-OTHER00000000000"
PROGRESS = "PROGRESS:transferring: 10"
CRC_ERROR = "ERROR:0x80B211CD:error|src=bgft|"


@dataclass
class Clock:
    """An install has no deadline, so the cap makes a broken ending fail, not hang."""

    now: float = 0.0
    sleeps: list[float] = field(default_factory=list)

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        assert self.now < 6 * 3600, "the install never ended"

    def monotonic(self) -> float:
        return self.now


@dataclass
class FakeForge:
    """Stands in for dump-forge: the content id is chosen per PKG file name."""

    ids: dict[str, str]
    changes: dict[str, Any] = field(default_factory=dict)
    seen: list[Path] = field(default_factory=list)

    def __call__(self, pkg: Path) -> Inspection:
        self.seen.append(pkg)
        info = Inspection(
            kind="pkg",
            title_name="Example Game",
            title_id="PPSA00000",
            content_id=self.ids[pkg.name],
            version="01.000.000",
            firmware="13.60",
            backport=(),
            emulators=(),
            findings=(),
            total_bytes=1,
            ps4_kind=False,
        )
        return replace(info, **self.changes)


def cfg(**changes: Any) -> config.Config:
    base = config.Config(host="10.0.0.2", host_ip="127.0.0.1", bind="127.0.0.1", port=0)
    return replace(base, **changes)


def tiny(tmp_path: Path, name: str = "a.pkg") -> Path:
    pkg = tmp_path / name
    pkg.write_bytes(FIXTURE.read_bytes())
    return pkg


def plain(tmp_path: Path, name: str, body: bytes = b"plain pkg") -> Path:
    pkg = tmp_path / name
    pkg.write_bytes(body)
    return pkg


def fixture_crc() -> bytes:
    with zipfile.ZipFile(FIXTURE) as archive:
        return archive.read(f"config/{CID}/playgo-chunk.crc")


def fake_suite(
    suite_transport: SuiteTransport,
    statuses: list[str],
    *,
    hook: Hook = lambda request: None,
    **replies: list[str],
) -> tuple[SuiteClient, list[httpx.Request]]:
    """`hook` runs before the canned reply, to inspect a request or to fail it."""
    queues = {"games": [""] * 9, "apps": [""] * 9, "install": ["STARTED"] * 9}
    inner, seen = suite_transport({**queues, **replies, "installstatus": statuses})

    def handle(request: httpx.Request) -> httpx.Response:
        hook(request)
        return inner.handle_request(request)

    transport = httpx.MockTransport(handle)
    client = SuiteClient("10.0.0.2", trace=lambda _: None, transport=transport)
    return client, seen


def cmds(seen: list[httpx.Request]) -> list[str]:
    return [request.url.params["cmd"] for request in seen]


def never_wait() -> None:
    raise AssertionError("wait_for_interrupt must not be called")


def run(
    pkgs: list[Path],
    suite: SuiteClient,
    forge: FakeForge | None = None,
    *,
    conf: config.Config | None = None,
    clock: Clock | None = None,
    wait: Callable[[], None] = never_wait,
    **options: Any,
) -> None:
    clock = clock or Clock()
    install_chain(
        conf or cfg(),
        pkgs,
        InstallOptions(**options),
        suite=suite,
        inspect=forge or FakeForge({pkg.name: CID for pkg in pkgs}),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        wait_for_interrupt=wait,
    )


def failure(*args: Any, **kwargs: Any) -> Ps5kitError:
    with pytest.raises(Ps5kitError) as caught:
        run(*args, **kwargs)
    return caught.value


@pytest.fixture
def servers(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    built: list[Any] = []
    real = server.make_server

    def spy(*args: Any, **kwargs: Any) -> Any:
        built.append(real(*args, **kwargs))
        return built[-1]

    monkeypatch.setattr(server, "make_server", spy)
    return built


@pytest.fixture
def staging_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "tmpdir"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def test_crc_flag_with_two_pkgs_exits_1_before_any_http(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    pkgs = [plain(tmp_path, "a.pkg"), plain(tmp_path, "b.pkg")]
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    error = failure(pkgs, suite, crc=plain(tmp_path, "a.crc"))

    assert error.code == ExitCode.GENERIC == 1
    assert "--crc applies only when installing a single PKG" in str(error)
    assert seen == []


def test_unreadable_later_pkg_exits_22_before_any_http(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    pkgs = [plain(tmp_path, "a.pkg"), tmp_path / "missing.pkg"]
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    assert failure(pkgs, suite).code == ExitCode.PKG_UNREADABLE == 22
    assert seen == []


def test_unreadable_crc_flag_exits_22_before_any_http(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    error = failure([plain(tmp_path, "a.pkg")], suite, crc=tmp_path / "missing.crc")

    assert error.code == ExitCode.PKG_UNREADABLE
    assert seen == []


def test_two_pkg_chain_sequence(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    servers: list[Any],
    staging_root: Path,
) -> None:
    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2})
    before = [(p.stat().st_size, hashlib.sha256(p.read_bytes()).digest()) for p in pkgs]
    suite, seen = fake_suite(
        suite_transport, ["IDLE", PROGRESS, f"DONE:{CID}", f"DONE:{CID2}"]
    )

    run(pkgs, suite, forge)

    one_pkg = ["games", "apps", "install", "installstatus"]
    assert cmds(seen) == ["installstatus", *one_pkg, "installstatus", *one_pkg]
    assert forge.seen == pkgs
    [httpd] = servers
    port = httpd.server_address[1]
    assert [r.url.params["arg"] for r in seen if r.url.params["cmd"] == "install"] == [
        f"http://127.0.0.1:{port}/{CID}.pkg",
        f"http://127.0.0.1:{port}/{CID2}.pkg",
    ]
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", port))
    assert before == [
        (p.stat().st_size, hashlib.sha256(p.read_bytes()).digest()) for p in pkgs
    ]
    assert not any(p.is_symlink() for p in pkgs)
    assert list(staging_root.iterdir()) == []


def test_submitted_url_is_fetchable(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    fetched: list[httpx.Response] = []

    def fetch(request: httpx.Request) -> None:
        if request.url.params["cmd"] != "install":
            return
        url = request.url.params["arg"]
        with httpx.Client(trust_env=False) as client:
            fetched.append(client.get(url, headers={"Range": "bytes=100-199"}))
            fetched.append(client.get(url.removesuffix(".pkg") + ".crc"))

    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], hook=fetch)

    run([tiny(tmp_path)], suite)

    part, crc = fetched
    assert part.status_code == 206
    assert part.content == FIXTURE.read_bytes()[100:200]
    assert crc.content == fixture_crc()


def test_gate_abort_10_no_submit(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2}, {"emulators": ("psp@/a",)})
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    error = failure(pkgs, suite, forge, keep_serving=True)

    assert error.code == ExitCode.GATE == 10
    assert cmds(seen) == ["installstatus"]
    assert f"not attempted: {pkgs[1]}" in capsys.readouterr().err


def test_force_submits_blocked_pkg_and_still_inspects(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pkg = tiny(tmp_path)
    forge = FakeForge({"a.pkg": CID}, {"findings": ("bad [red]eboot",)})
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"])

    run([pkg], suite, forge, force=True)

    assert forge.seen == [pkg]
    assert "install" in cmds(seen)
    err = capsys.readouterr().err
    assert "Blockers: findings: bad [red]eboot" in err
    assert "--force" in err


def test_missing_crc_warns_and_continues(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"])

    run([plain(tmp_path, "a.pkg")], suite)

    assert "no CRC sidecar; proceeding without" in capsys.readouterr().err
    assert "install" in cmds(seen)


def test_crc_flag_served_verbatim(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    served: list[bytes] = []

    def fetch(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            url = request.url.params["arg"].removesuffix(".pkg") + ".crc"
            served.append(httpx.get(url, trust_env=False).content)

    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], hook=fetch)

    run([tiny(tmp_path)], suite, crc=plain(tmp_path, "x.crc", b"override"))

    assert served == [b"override"]


def test_corrupt_crc_member_exits_1_without_submit(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    pkg = tmp_path / "a.pkg"
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr(f"config/{CID}/playgo-chunk.crc", b"CRCBYTES")
    pkg.write_bytes(pkg.read_bytes().replace(b"CRCBYTES", b"XXXXXXXX"))
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    error = failure([pkg], suite)

    assert error.code == ExitCode.GENERIC
    assert "cannot stage" in str(error)
    assert "install" not in cmds(seen)


def test_non_started_11(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, seen = fake_suite(
        suite_transport, ["IDLE"], install=["ERROR:install already running"]
    )

    error = failure([tiny(tmp_path)], suite)

    assert error.code == ExitCode.INSTALL_ERROR == 11
    err = capsys.readouterr().err
    assert "http://10.0.0.2:17382/api?cmd=install&arg=" in err
    assert "replied ERROR:install already running" in err
    assert "can take up to 60 minutes to clear" in err
    assert cmds(seen)[-1] == "install"


def test_done_other_id_keeps_polling(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    suite, _ = fake_suite(
        suite_transport, ["IDLE", OTHER_DONE, OTHER_DONE, f"DONE:{CID}"]
    )

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.sleeps == [15, 15, 15]


def test_stale_error_ignored_once(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    suite, _ = fake_suite(suite_transport, [CRC_ERROR] * 3)

    error = failure([tiny(tmp_path)], suite, clock=clock)

    assert error.code == ExitCode.INSTALL_ERROR
    assert clock.sleeps == [15, 15]


def test_stale_done_same_id_ignored_once(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    suite, _ = fake_suite(suite_transport, [f"DONE:{CID}"] * 3)

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.sleeps == [15, 15]


def test_previous_pkg_done_is_stale_for_a_pkg_sharing_its_content_id(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    """A patch shares the base's content id, so it must not inherit DONE or the CRC."""
    pkgs = [tiny(tmp_path), plain(tmp_path, "patch.pkg", b"patch bytes")]
    served: list[tuple[bytes, int]] = []

    def fetch(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            url = request.url.params["arg"]
            crc = url.removesuffix(".pkg") + ".crc"
            with httpx.Client(trust_env=False) as client:
                served.append((client.get(url).content, client.get(crc).status_code))

    clock = Clock()
    suite, _ = fake_suite(suite_transport, ["IDLE", *[f"DONE:{CID}"] * 3], hook=fetch)

    run(pkgs, suite, clock=clock)

    assert clock.sleeps == [15, 15, 15]
    assert served == [(FIXTURE.read_bytes(), 200), (b"patch bytes", 404)]


def test_error_fails_chain(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg"), plain(tmp_path, "c.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2, "c.pkg": CID3})
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}", CRC_ERROR])

    error = failure(pkgs, suite, forge)

    assert error.code == ExitCode.INSTALL_ERROR
    lines = capsys.readouterr().err.splitlines()
    assert CRC_ERROR in lines
    assert any("missing or wrong `.crc` sidecar" in line for line in lines)
    assert f"not attempted: {pkgs[2]}" in lines
    assert forge.seen == pkgs[:2]
    assert cmds(seen).count("install") == 2


def lose_the_suite(polls: Collection[int]) -> Hook:
    """Poll 0 is the drain before the chain."""
    count = itertools.count()

    def hook(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "installstatus" and next(count) in polls:
            raise httpx.ConnectError("no route to host", request=request)

    return hook


def test_slow_install_has_no_deadline(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    slow = [f"PROGRESS:transferring: {pct}" for pct in range(0, 100, 5)]
    replies = [reply for reply in slow for _ in range(39)]
    clock = Clock()
    suite, _ = fake_suite(suite_transport, ["IDLE", *replies, f"DONE:{CID}"])

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.now > 3 * 3600
    assert "not advanced" not in capsys.readouterr().err


def test_silent_console_exits_12_after_5_minutes(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    lost = lose_the_suite(range(2, 999))
    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS], hook=lost)

    error = failure([tiny(tmp_path)], suite, clock=clock)

    assert error.code == ExitCode.NETWORK == 12
    assert "no answer for 5 min" in str(error)
    assert clock.now == 30 + 300


def test_silence_counts_only_in_a_row(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    lost = lose_the_suite({*range(1, 20), *range(21, 40)})
    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS, f"DONE:{CID}"], hook=lost)

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.now == 40 * 15


def test_console_that_still_reads_the_pkg_is_not_silent(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    """The Suite can die while the console's own downloader goes on."""
    urls: list[str] = []
    lost = lose_the_suite(range(1, 60))

    def hook(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            urls.append(request.url.params["arg"])
        lost(request)

    class ReadingClock(Clock):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            httpx.get(urls[0], headers={"Range": "bytes=0-15"}, trust_env=False)

    clock = ReadingClock()
    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], hook=hook)

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.now == 60 * 15


def test_suite_that_answers_with_errors_is_not_silent(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    clock = Clock()
    not_found: list[Any] = [None] * 60
    suite, _ = fake_suite(suite_transport, ["IDLE", *not_found, f"DONE:{CID}"])

    run([tiny(tmp_path)], suite, clock=clock)

    assert clock.now == 61 * 15


def test_stalled_install_warns_once_and_goes_on(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, _ = fake_suite(suite_transport, ["IDLE", *[PROGRESS] * 99, f"DONE:{CID}"])

    run([tiny(tmp_path)], suite)

    [warning] = [
        line for line in capsys.readouterr().err.splitlines() if "not advanced" in line
    ]
    assert CID in warning
    assert "10 min" in warning
    assert "Ctrl+C" in warning


def test_second_stall_warns_again(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    replies = [PROGRESS] * 50 + ["PROGRESS:transferring: 11"] * 50
    suite, _ = fake_suite(suite_transport, ["IDLE", *replies, f"DONE:{CID}"])

    run([tiny(tmp_path)], suite)

    assert capsys.readouterr().err.count("not advanced") == 2


def test_timeout_mins_override(tmp_path: Path, suite_transport: SuiteTransport) -> None:
    clock = Clock()
    suite, _ = fake_suite(suite_transport, ["IDLE", *[PROGRESS] * 200])

    error = failure([tiny(tmp_path)], suite, clock=clock, timeout_mins=1)

    assert error.code == ExitCode.TIMEOUT == 13
    assert clock.sleeps == [15] * 4


def test_poll_network_error_is_printed_and_polling_continues(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    polls = iter(range(10))

    def flaky(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "installstatus" and next(polls) == 2:
            raise httpx.ConnectError("link [bold]down", request=request)

    suite, _ = fake_suite(
        suite_transport, ["IDLE", PROGRESS, f"DONE:{CID}"], hook=flaky
    )

    run([tiny(tmp_path)], suite)

    captured = capsys.readouterr()
    assert "ConnectError: link [bold]down" in captured.err
    assert "transferring: 10%" in captured.out


def test_poll_trace_is_raw_reply_not_repr(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS, f"DONE:{CID}"])

    run([tiny(tmp_path)], suite)

    captured = capsys.readouterr()
    assert "PROGRESS:" in captured.err
    assert "InstallStatus(" not in captured.err


def test_drain_network_error_12(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    def refuse(request: httpx.Request) -> None:
        raise httpx.ConnectError("refused", request=request)

    suite, seen = fake_suite(suite_transport, [], hook=refuse)

    assert failure([tiny(tmp_path)], suite).code == ExitCode.NETWORK == 12
    assert seen == []


def test_bind_failure_14_no_submit(
    tmp_path: Path, suite_transport: SuiteTransport, staging_root: Path
) -> None:
    suite, seen = fake_suite(suite_transport, ["IDLE"])

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        conf = cfg(port=taken.getsockname()[1])
        error = failure([tiny(tmp_path)], suite, conf=conf)

    assert error.code == ExitCode.PORT_IN_USE == 14
    assert cmds(seen) == ["installstatus"]
    assert list(staging_root.iterdir()) == []


def test_lan_warning_printed_once_for_wildcard_bind(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(net, "lan_interfaces", lambda: ["eth0", "wlan0"])
    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2})
    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}", f"DONE:{CID2}"])

    run(pkgs, suite, forge, conf=cfg(bind="0.0.0.0"))

    assert capsys.readouterr().err.count("2 LAN interfaces (eth0, wlan0)") == 1


@pytest.mark.parametrize(
    ("replies", "code"),
    [
        ([f"DONE:{CID}"], None),
        ([CRC_ERROR], ExitCode.INSTALL_ERROR),
        ([PROGRESS] * 10, ExitCode.TIMEOUT),
    ],
)
def test_keep_serving(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    replies: list[str],
    code: ExitCode | None,
) -> None:
    urls: list[str] = []
    served: list[int] = []
    shown: list[str] = []

    def remember(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            urls.append(request.url.params["arg"])

    def wait() -> None:
        shown.append(capsys.readouterr().err)
        served.append(httpx.get(urls[0], trust_env=False).status_code)
        raise KeyboardInterrupt

    suite, _ = fake_suite(suite_transport, ["IDLE", *replies], hook=remember)
    options: dict[str, Any] = {"wait": wait, "keep_serving": True, "timeout_mins": 1}

    if code is None:
        run([tiny(tmp_path)], suite, **options)
    else:
        assert failure([tiny(tmp_path)], suite, **options).code == code

    assert served == [200]
    [during_hold] = shown
    assert (f"install of {CID}" in during_hold) == (code is not None)


def test_keep_serving_holds_after_the_console_goes_silent(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    held: list[bool] = []

    def wait() -> None:
        held.append(True)
        raise KeyboardInterrupt

    lost = lose_the_suite(range(1, 999))
    suite, _ = fake_suite(suite_transport, ["IDLE"], hook=lost)

    error = failure([tiny(tmp_path)], suite, wait=wait, keep_serving=True)

    assert (error.code, held) == (ExitCode.NETWORK, [True])


def test_keep_serving_does_not_hold_for_a_pkg_that_was_not_submitted(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    submits = itertools.count()

    def hook(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install" and next(submits) == 1:
            raise httpx.ConnectError("no route to host", request=request)

    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2})
    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], hook=hook)

    assert failure(pkgs, suite, forge, keep_serving=True).code == ExitCode.NETWORK


def test_ctrl_c_mid_flight(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    servers: list[Any],
    staging_root: Path,
) -> None:
    def interrupt(seconds: float) -> None:
        raise KeyboardInterrupt

    suite, _ = fake_suite(suite_transport, ["IDLE"])
    clock = Clock()
    clock.sleep = interrupt  # type: ignore[method-assign]

    with pytest.raises(KeyboardInterrupt):
        run([tiny(tmp_path)], suite, clock=clock, keep_serving=True)

    err = capsys.readouterr().err
    assert "may still finish or error" in err
    assert "Check `ps5kit status`" in err
    assert "installstatus`" not in err
    [httpd] = servers
    assert httpd.socket.fileno() == -1
    assert list(staging_root.iterdir()) == []


def test_title_id_match_warns_and_proceeds(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    row = "PPSA00000|Installed [Title]|/user/app/PPSA00000|123|ps5|1.02.000"
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], games=[row])

    run([tiny(tmp_path)], suite)

    err = capsys.readouterr().err
    assert "PPSA00000 already installed (version 1.02.000)" in err
    assert "install" in cmds(seen)


def test_installed_title_lookup_failure_warns_and_proceeds(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"], games=[])

    run([tiny(tmp_path)], suite)

    assert "installed-title lookup failed" in capsys.readouterr().err
    assert "install" in cmds(seen)


def test_reinstall_flag_is_noop_v01(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    suite, seen = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"])

    run([tiny(tmp_path)], suite, reinstall=True)

    assert InstallOptions(reinstall=True).reinstall
    assert "install" in cmds(seen)


def fetching_suite(
    suite_transport: SuiteTransport,
) -> SuiteClient:
    """The console fetches the PKG while the job is already showing progress."""
    urls: list[str] = []
    polls: list[int] = []

    def fetch(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            urls.append(request.url.params["arg"])
        if request.url.params["cmd"] == "installstatus":
            polls.append(1)
            if len(polls) == 3:
                assert httpx.get(urls[0], trust_env=False).status_code == 200

    replies = ["IDLE", PROGRESS, f"DONE:{CID}"]
    return fake_suite(suite_transport, replies, hook=fetch)[0]


def test_chain_receipt_on_a_terminal(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    pkg = tiny(tmp_path)
    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS, f"DONE:{CID}"])

    run([pkg], suite)

    out = ui.strip(capsys.readouterr().out)
    assert "=>" in out
    assert f"INSTALLED  {pkg}\n" in out
    assert "  next: ps5kit launch PPSA00000\n" in out


def test_chain_quotes_the_title_id_it_suggests(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The title id comes from the PKG, and the receipt invites a copy and paste."""
    fake_tty(stderr=True)
    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"])

    run([tiny(tmp_path)], suite, FakeForge({"a.pkg": CID}, {"title_id": "X;reboot"}))

    assert "  next: ps5kit launch 'X;reboot'\n" in capsys.readouterr().out


def test_chain_failure_receipt_has_reason_hint_and_rest(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    pkgs = [tiny(tmp_path), plain(tmp_path, "b.pkg")]
    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS, CRC_ERROR])

    error = failure(pkgs, suite)

    assert (error.code, error.shown) == (ExitCode.INSTALL_ERROR, True)
    captured = capsys.readouterr()
    lines = ui.strip(captured.out).splitlines()
    assert any(line.endswith(f"STOPPED AT 10%  {pkgs[0]}") for line in lines)
    assert f"  {CRC_ERROR}" in lines
    assert f"  {error_hint(CRC_ERROR)}" in lines
    assert f"  not attempted: {pkgs[1]}" in lines
    assert "not attempted" not in captured.err


def test_chain_on_a_terminal_shows_only_the_pkg_and_the_receipt(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)

    run([tiny(tmp_path)], fetching_suite(suite_transport))

    captured = capsys.readouterr()
    assert captured.err == f"PKG 1/1: Example Game [{CID}]\n"
    assert "INSTALLED  " in captured.out
    assert "-> 200" not in captured.out


def test_chain_verbose_shows_every_technical_line(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Compared without spaces: lines above the ship wrap at the terminal's width."""
    fake_tty(stderr=True)

    run([tiny(tmp_path)], fetching_suite(suite_transport), verbose=True)

    captured = capsys.readouterr()
    text = "".join((captured.out + captured.err).split())
    for line in (
        "installstatusbeforethechain:IDLE",
        "cmd=installstatus->200",
        "Blockers:none.Warnings:none.",
        "submittinghttp://",
        "[15s]PROGRESS:",
        f"GET/{CID}.pkg->200",
        f"[30s]DONE:{CID}",
        "INSTALLED",
    ):
        assert line in text


def test_chain_shows_the_replies_of_a_console_that_never_starts(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    suite, _ = fake_suite(suite_transport, ["IDLE", *["BUSY"] * 9])

    error = failure([tiny(tmp_path)], suite, timeout_mins=1)

    assert error.code == ExitCode.TIMEOUT
    assert "[15s] BUSY\n[30s] BUSY\n" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"backport": ("13.60",)}, "Warnings: backport applied: 13.60."),
        ({"findings": ("odd",)}, "Blockers: findings: odd."),
    ],
)
def test_chain_summary_shows_when_the_gate_has_something_to_say(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, Any],
    reason: str,
) -> None:
    fake_tty(stderr=True)
    suite, _ = fake_suite(suite_transport, ["IDLE", f"DONE:{CID}"])

    run([tiny(tmp_path)], suite, FakeForge({"a.pkg": CID}, changes), force=True)

    assert reason in capsys.readouterr().err


def test_chain_logs_reach_a_redirected_stderr(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty()

    run([tiny(tmp_path)], fetching_suite(suite_transport))

    captured = capsys.readouterr()
    assert f"GET /{CID}.pkg -> 200" in captured.err
    assert f"[15s] {PROGRESS}\n" in captured.err
    assert f"[30s] DONE:{CID}\n" in captured.err
    assert "-> 200" not in captured.out


def test_chain_switch_off_keeps_the_plain_bar_and_the_logs(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty()

    run([tiny(tmp_path)], fetching_suite(suite_transport), conf=cfg(animations=False))

    captured = capsys.readouterr()
    assert "=>" not in captured.out
    assert "INSTALLED  " in captured.out
    assert f"[15s] {PROGRESS}" in captured.err


@pytest.mark.parametrize(
    ("final", "headline"),
    [(f"DONE:{CID}", "INSTALLED  "), (CRC_ERROR, "STOPPED AT 10%  ")],
)
def test_chain_receipt_prints_before_keep_serving_holds(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    final: str,
    headline: str,
) -> None:
    fake_tty(stderr=True)
    urls: list[str] = []
    before: list[str] = []

    def remember(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            urls.append(request.url.params["arg"])

    def wait() -> None:
        captured = capsys.readouterr()
        before.append(captured.out)
        assert f"install of {CID}" not in captured.out + captured.err
        httpx.get(urls[0], trust_env=False)
        raise KeyboardInterrupt

    replies = ["IDLE", PROGRESS, final]
    suite, _ = fake_suite(suite_transport, replies, hook=remember)

    if final == CRC_ERROR:
        failure([tiny(tmp_path)], suite, wait=wait, keep_serving=True)
    else:
        run([tiny(tmp_path)], suite, wait=wait, keep_serving=True)

    assert headline in before[0]
    assert f"GET /{CID}.pkg -> 200" in capsys.readouterr().err


def test_chain_long_success_ends_in_fireworks(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_tty(stderr=True)
    finales: list[str] = []
    monkeypatch.setattr(
        effects, "fireworks", lambda text: bool(finales.append(text)) or True
    )
    pkg = tiny(tmp_path)
    suite, _ = fake_suite(suite_transport, ["IDLE", *[PROGRESS] * 4, f"DONE:{CID}"])

    run([pkg], suite)

    [text] = finales
    assert text.startswith(f"INSTALLED  {pkg}\n")


@pytest.mark.parametrize("statuses", [[f"DONE:{CID}"], [CRC_ERROR]])
@pytest.mark.parametrize("names", [["odd"], ["a.pkg", "odd"]])
def test_chain_survives_a_file_name_that_is_not_utf8(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    names: list[str],
    statuses: list[str],
) -> None:
    fake_tty(stderr=True)
    odd = os.fsdecode(b"Edi\xe7\xe3o.pkg")
    try:
        pkgs = [tiny(tmp_path, odd if name == "odd" else name) for name in names]
    except OSError as err:
        if err.errno != errno.EILSEQ:
            raise
        pytest.skip("this file system accepts only UTF-8 names")
    first = [PROGRESS, f"DONE:{CID}"] * (len(pkgs) - 1)
    suite, _ = fake_suite(suite_transport, ["IDLE", *first, PROGRESS, *statuses * 2])

    with contextlib.suppress(Ps5kitError):
        run(pkgs, suite)

    out = ui.strip(capsys.readouterr().out)
    shown = f"{tmp_path}/Edi\\udce7\\udce3o.pkg\n"
    if statuses == [CRC_ERROR]:
        assert f"STOPPED AT 10%  {shown}" in out
        assert f"  {CRC_ERROR}\n  PlayGo CRC mismatch" in out
    else:
        assert f"INSTALLED  {shown}" in out
