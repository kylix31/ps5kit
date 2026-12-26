import os
from pathlib import Path

import pytest

from ps5kit import ExitCode, Ps5kitError, install
from ps5kit.install import Outcome, classify
from ps5kit.suite import parse_install_status

CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
ERROR = "ERROR:0x80B211CD:error|src=bgft|"


@pytest.mark.parametrize("name", ["missing.pkg", "."])
def test_check_readable_missing_exits_22(tmp_path: Path, name: str) -> None:
    pkg = tmp_path / name
    with pytest.raises(Ps5kitError, match="pkg not readable") as caught:
        install.check_readable(pkg)
    assert caught.value.code == ExitCode.PKG_UNREADABLE == 22


def test_check_readable_requires_read_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pkg = tmp_path / "game.pkg"
    pkg.write_bytes(b"x")
    install.check_readable(pkg)
    monkeypatch.setattr(os, "access", lambda path, mode: False)
    with pytest.raises(Ps5kitError):
        install.check_readable(pkg)


def test_done_expected_is_done() -> None:
    status = parse_install_status(f"DONE:{CID}")
    assert classify(status, CID, None) == (Outcome.DONE, None)
    assert classify(status, CID, ERROR) == (Outcome.DONE, ERROR)


def test_done_other_id_is_pending() -> None:
    status = parse_install_status("DONE:UP0000-PPSA00000_00-OTHER00000000000")
    assert classify(status, CID, None) == (Outcome.PENDING, None)


@pytest.mark.parametrize("raw", ["PROGRESS:transferring: 40", "garbage"])
def test_progress_is_pending(raw: str) -> None:
    status = parse_install_status(raw)
    assert classify(status, CID, ERROR) == (Outcome.PENDING, ERROR)


@pytest.mark.parametrize(
    "raw",
    [
        "IDLE",
        "ERROR:0x80EE0002:status polling timed out",
        "ERROR:0x80EE0007:status queries unreachable",
    ],
)
def test_suite_that_stopped_watching_is_not_a_failure(raw: str) -> None:
    status = parse_install_status(raw)
    assert classify(status, CID, ERROR) == (Outcome.UNWATCHED, ERROR)


def test_stale_end_of_watching_is_ignored_once() -> None:
    raw = "ERROR:0x80EE0002:status polling timed out"
    status = parse_install_status(raw)
    assert classify(status, CID, raw) == (Outcome.PENDING, None)
    assert classify(status, CID, None) == (Outcome.UNWATCHED, None)


def test_stale_error_ignored_once_then_fails() -> None:
    status = parse_install_status(ERROR)
    outcome, stale = classify(status, CID, ERROR)
    assert (outcome, stale) == (Outcome.PENDING, None)
    assert classify(status, CID, stale) == (Outcome.FAILED, None)


def test_different_error_fails_immediately() -> None:
    status = parse_install_status("ERROR:install already running")
    assert classify(status, CID, ERROR) == (Outcome.FAILED, ERROR)


def test_stale_done_same_id_ignored_once() -> None:
    status = parse_install_status(f"DONE:{CID}")
    outcome, stale = classify(status, CID, f"DONE:{CID}")
    assert (outcome, stale) == (Outcome.PENDING, None)
    assert classify(status, CID, stale) == (Outcome.DONE, None)


@pytest.mark.parametrize(
    ("raw", "remedy"),
    [
        ("ERROR:0x80B211CD:error", "missing or wrong `.crc` sidecar"),
        ("ERROR:0x80B21106:error", "CRC chunk mismatch"),
        ("ERROR:0x80EE0001:error|src=digital|", "fakelib/libScePsml.sprx"),
        ("ERROR:0x80EE0001:error|src=digital|", "without the emulator files"),
        ("ERROR:install already running", "ps5kit status"),
        ("ERROR:install already running", "up to 60 minutes"),
    ],
)
def test_error_hint_known_codes(raw: str, remedy: str) -> None:
    assert remedy in install.error_hint(raw)


@pytest.mark.parametrize("code", ["0xFFFFFFFE", "0x80EE0006"])
def test_lost_installer_hint_loads_the_suite_again(code: str) -> None:
    """The Suite refuses every install until it is loaded again, so a retry is lost."""
    hint = install.error_hint(f"ERROR:{code}:install refused")
    assert (
        "close any open game and run `ps5kit bootstrap` (it can crash the console)"
    ) in hint
    assert "restart the console and run elnino again" in hint
    assert "retry" not in hint
    assert "installstatus" not in hint


@pytest.mark.parametrize(
    "raw",
    [
        "ERROR:0xDEADBEEF:error",
        "ERROR:0x80EE0001:error|src=bgft|",
    ],
)
def test_error_hint_unknown(raw: str) -> None:
    hint = install.error_hint(raw)
    assert "unknown code" in hint
    assert install.ISSUES_URL in hint
    assert "\n" not in hint
