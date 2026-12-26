"""A failure with a known way out names it, on a line of its own."""

import socket
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from test_install_chain import (
    PROGRESS,
    Clock,
    SuiteTransport,
    fake_suite,
    lose_the_suite,
    plain,
)
from test_install_chain import failure as failed_install

from ps5kit import ExitCode, Ps5kitError, cli, config, elfldr, forge, install, server
from ps5kit.forge import Inspection
from ps5kit.suite import SuiteClient

HOST = "10.0.0.2"
SEE_STATUS = "ps5kit status"
ANOTHER_PKG = (
    "use another PKG, or rebuild it with ps5kit convert from a folder dump "
    "without those files"
)
FIRMWARE = (
    "check ps5.firmware, or run it without --strict-fw; do not move the console to "
    "newer firmware, which removes the jailbreak"
)
ELNINO = "check ps5kit status; if the console is up, run elnino on it again"
PAYLOADS = "put the file there, or set payloads.suite_elf and payloads.kstuff_elf"
FORGE = "install ps5-dump-forge, or set tools.dump_forge"


def failure(act: Callable[[], object]) -> Ps5kitError:
    with pytest.raises(Ps5kitError) as caught:
        act()
    return caught.value


def inspection(**changes: object) -> Inspection:
    values: dict[str, object] = {
        "kind": "pkg",
        "title_id": None,
        "content_id": "UP0000-PPSA00000_00-PS5KITFIXTURE000",
        "title_name": None,
        "version": None,
        "firmware": "13.60",
        "backport": (),
        "emulators": (),
        "findings": (),
        "total_bytes": None,
        "ps4_kind": False,
    }
    return Inspection(**(values | changes))


@pytest.fixture
def cfg(tmp_path: Path) -> config.Config:
    for name in ("suite.elf", "kstuff.elf"):
        (tmp_path / name).write_bytes(b"elf")
    return config.Config(
        host=HOST,
        suite_elf=tmp_path / "suite.elf",
        kstuff_elf=tmp_path / "kstuff.elf",
    )


def bootstrap(cfg: config.Config, *, down: tuple[object, ...] = ()) -> Ps5kitError:
    """`down` holds 9021, 9113 or `ping`; the clock never waits."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return failure(
        lambda: elfldr.bootstrap(
            cfg,
            wait_elfldr_secs=0,
            ping=lambda host: "ping" not in down,
            tcp_open=lambda host, port: port not in down,
            send=lambda host, path: 3,
            sleep=sleep,
            monotonic=lambda: now[0],
        )
    )


@pytest.mark.parametrize("shown", [False, True])
def test_guard_prints_the_step_once_even_after_a_receipt(
    capsys: pytest.CaptureFixture[str], shown: bool
) -> None:
    error = Ps5kitError("it broke", ExitCode.GATE, next_step=SEE_STATUS)
    error.shown = shown

    @cli.guard
    def fail() -> None:
        raise error

    with pytest.raises(SystemExit) as caught:
        fail()

    out, err = capsys.readouterr()
    assert (caught.value.code, out) == (10, "")
    assert err == ("" if shown else "it broke\n") + "next: ps5kit status\n"


def test_unreachable_suite() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    suite = SuiteClient(HOST, transport=httpx.MockTransport(refuse))
    error = failure(suite.info)
    assert (error.code, error.next_step) == (ExitCode.NETWORK, SEE_STATUS)
    assert "next:" not in str(error)


def test_suite_that_answers_with_an_http_error_is_not_unreachable() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(404))
    assert failure(SuiteClient(HOST, transport=transport).info).next_step is None


def test_console_lost_during_an_install(
    tmp_path: Path, suite_transport: SuiteTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    suite, _ = fake_suite(
        suite_transport, ["IDLE", PROGRESS], hook=lose_the_suite(range(2, 999))
    )
    error = failed_install([plain(tmp_path, "a.pkg")], suite, clock=Clock())
    assert (error.code, error.next_step) == (ExitCode.NETWORK, SEE_STATUS)
    assert SEE_STATUS not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "step"),
    [
        ({"emulators": ("fakelib/x.sprx",)}, ANOTHER_PKG),
        ({"findings": ("odd",)}, ANOTHER_PKG),
        ({"firmware": "99.00"}, FIRMWARE),
        ({"firmware": "99.00", "findings": ("odd",)}, ANOTHER_PKG),
        ({"kind": "folder"}, None),
        ({"ps4_kind": True}, None),
    ],
)
def test_gate(changes: dict[str, object], step: str | None) -> None:
    info = inspection(**changes)
    gate = install.evaluate_gate(info, console_fw="14.20", strict_fw=True)
    assert failure(lambda: install.require_gate(gate)).next_step == step


def test_open_gate_has_no_step() -> None:
    info = inspection(firmware="99.00")
    gate = install.evaluate_gate(info, console_fw="14.20", strict_fw=False)
    assert (gate.blockers, gate.next_step) == ((), None)


def test_folder_where_a_pkg_is_expected(tmp_path: Path) -> None:
    folder = tmp_path / "My Game"
    folder.mkdir()
    error = failure(lambda: install.check_readable(folder))
    assert error.code == ExitCode.PKG_UNREADABLE
    assert error.next_step == "ps5kit convert FOLDER -o OUT.pkg"
    missing = failure(lambda: install.check_readable(tmp_path / "missing.pkg"))
    assert missing.next_step is None


def test_port_in_use() -> None:
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        error = failure(
            lambda: server.make_server("127.0.0.1", port, {}.get, trace=print)
        )
    assert error.next_step == (
        "find out what uses the port; if it is another install, wait for it"
    )


def test_port_9021_closed(cfg: config.Config) -> None:
    error = bootstrap(cfg, down=(9021,))
    assert str(error) == "elfldr socket (9021) did not open within 0s"
    assert error.next_step == ELNINO


@pytest.mark.parametrize(
    "cause", [ConnectionRefusedError(), TimeoutError(), OSError("broken")]
)
def test_payload_that_cannot_be_sent(
    cfg: config.Config, monkeypatch: pytest.MonkeyPatch, cause: OSError
) -> None:
    monkeypatch.setattr(socket, "create_connection", Mock(side_effect=cause))
    error = failure(lambda: elfldr.send_payload(HOST, cfg.suite_elf))
    assert error.next_step == ELNINO


def test_port_9113_that_does_not_open(cfg: config.Config) -> None:
    assert bootstrap(cfg, down=(9113,)).next_step == (
        "download the Suite payload again; its first v8.2.0 upload does not start "
        "on 14.20"
    )


def test_console_gone_after_kstuff(cfg: config.Config) -> None:
    error = bootstrap(cfg, down=("ping",))
    assert str(error) == "post-kstuff drop: ping unreachable"
    assert error.next_step == (
        "ps5kit status; if ping is down, the console crashed: ps5kit recover"
    )


def test_host_not_set() -> None:
    error = failure(lambda: config.require_host(config.Config()))
    assert str(error) == "ps5 host not set"
    assert error.next_step == "ps5kit config set ps5.host <ip>, or pass --host <ip>"


def test_missing_payload(cfg: config.Config, tmp_path: Path) -> None:
    absent = tmp_path / "absent.elf"
    assert failure(lambda: elfldr.send_payload(HOST, absent)).next_step == PAYLOADS
    cfg.suite_elf.unlink()
    assert bootstrap(cfg).next_step == PAYLOADS


def test_missing_dump_forge(tmp_path: Path) -> None:
    absent = str(tmp_path / "absent")
    inspected = failure(
        lambda: forge.inspect_pkg(absent, tmp_path / "a.pkg", trace=print)
    )
    converted = failure(
        lambda: forge.convert(
            absent,
            tmp_path,
            tmp_path / "a.pkg",
            kraken="fast",
            threads=None,
            on_progress=lambda stage, done, total: None,
            trace=print,
        )
    )
    assert [inspected.next_step, converted.next_step] == [FORGE, FORGE]
