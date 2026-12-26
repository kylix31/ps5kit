"""An install goes on after the Suite stops watching it: the file server is the witness."""

from collections.abc import Collection
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_install_chain import (
    CID,
    CID2,
    PROGRESS,
    Clock,
    FakeForge,
    SuiteTransport,
    cfg,
    failure,
    fake_suite,
    lose_the_suite,
    plain,
    run,
)

from ps5kit import ExitCode

GAVE_UP = "ERROR:0x80EE0002:status polling timed out"
UNREACHABLE = "ERROR:0x80EE0007:status queries unreachable"
STOPPED_WATCHING = [GAVE_UP, UNREACHABLE, "IDLE"]
FIRST_HALF, SECOND_HALF, WHOLE = "0-499", "500-999", "0-999"
HOUR = 3600
FOR_HOURS = 999


class Console(Clock):
    """Reads one range of the submitted PKG per poll; `None` is a poll without a read."""

    def __init__(self, *ranges: str | None) -> None:
        super().__init__()
        self._ranges = iter(ranges)
        self._url = ""
        self._http = httpx.Client(trust_env=False)

    def note_url(self, request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            self._url = request.url.params["arg"]

    def sleep(self, seconds: float) -> None:
        """The HEAD waits its turn on the connection, so the read is on record by then."""
        super().sleep(seconds)
        if wanted := next(self._ranges, None):
            reply = self._http.get(self._url, headers={"Range": f"bytes={wanted}"})
            assert reply.status_code == 206
            self._http.head(self._url)


class RetryingConsole(Console):
    """Asks on every poll, but gets no byte of a PKG."""

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        self._http.head(self._url)
        assert self._http.get(f"{self._url}.gone").status_code == 404


def big(tmp_path: Path, name: str = "a.pkg") -> Path:
    return plain(tmp_path, name, bytes(1000))


@pytest.mark.parametrize("raw", STOPPED_WATCHING)
def test_console_that_reads_on_gets_the_whole_pkg(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    raw: str,
) -> None:
    console = Console(FIRST_HALF, *[None] * 10, SECOND_HALF)
    statuses = ["IDLE", PROGRESS, *[raw] * FOR_HOURS]
    suite, _ = fake_suite(suite_transport, statuses, hook=console.note_url)

    run([big(tmp_path)], suite, clock=console)

    out, err = capsys.readouterr()
    assert console.now == 12 * 15 + 15 + 300
    assert "transferring: 50%" in out
    assert "transferring: 100%" in out
    assert err.count(f"stopped following the install of {CID} ({raw})") == 1
    assert err.count("could not confirm the end") == 1
    assert "read 100% of the PKG" in err
    assert "on the TV" in err
    assert "unknown code" not in err


@pytest.mark.parametrize("raw", STOPPED_WATCHING)
@pytest.mark.parametrize("console_type", [Console, RetryingConsole])
def test_console_that_stops_reading_fails_with_11_after_an_hour(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    console_type: type[Console],
    raw: str,
) -> None:
    console = console_type(FIRST_HALF)
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[raw] * FOR_HOURS], hook=console.note_url
    )

    error = failure([big(tmp_path)], suite, clock=console)

    assert error.code == ExitCode.INSTALL_ERROR == 11
    assert "stopped reading the PKG at 50%" in str(error)
    assert console.now == 15 + 15 + HOUR
    assert capsys.readouterr().err.count("has not advanced for 10 min") == 1


def test_download_paused_for_50_minutes_goes_on(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    console = Console(FIRST_HALF, *[None] * 200, SECOND_HALF)
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    run([big(tmp_path)], suite, clock=console)

    assert console.now == 202 * 15 + 15 + 300


def test_99_percent_is_enough_because_the_zip_tail_may_stay_unread(
    tmp_path: Path, suite_transport: SuiteTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    console = Console("0-989")
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    run([big(tmp_path)], suite, clock=console)

    assert "read 99% of the PKG" in capsys.readouterr().err


def test_98_percent_is_not_enough(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    console = Console("0-988")
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    assert "at 98%" in str(failure([big(tmp_path)], suite, clock=console))


def test_reading_the_same_bytes_twice_counts_once(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    console = Console(FIRST_HALF, "250-499", FIRST_HALF)
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    assert "at 50%" in str(failure([big(tmp_path)], suite, clock=console))


@pytest.mark.parametrize("rest", [SECOND_HALF, WHOLE])
def test_part_downloaded_by_an_earlier_run_counts(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    rest: str,
) -> None:
    """The console may resume, and then this server never sends the first part."""
    console = Console(None, rest)
    statuses = ["IDLE", "PROGRESS:transferring:50", *[GAVE_UP] * FOR_HOURS]
    suite, _ = fake_suite(suite_transport, statuses, hook=console.note_url)

    run([big(tmp_path)], suite, clock=console)

    assert "read 100% of the PKG" in capsys.readouterr().err


def test_best_reading_of_a_resumed_download_counts(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    """50.9% came earlier, and the Suite rounds down: 52.0 to 52, then 52.9 to 52."""
    console = Console("509-519", "520-528", "529-994")
    statuses = [
        "IDLE",
        "PROGRESS:transferring:52",
        "PROGRESS:transferring:52",
        *[GAVE_UP] * FOR_HOURS,
    ]
    suite, _ = fake_suite(suite_transport, statuses, hook=console.note_url)

    run([big(tmp_path)], suite, clock=console)


@pytest.mark.parametrize(
    "other", [PROGRESS, f"DONE:{CID2}", "ERROR:0x80431068:install refused"]
)
def test_later_replies_are_about_another_install(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    other: str,
) -> None:
    """A Suite that lost an install never follows it again, but it takes new ones."""
    console = Console(FIRST_HALF, None, None, SECOND_HALF)
    statuses = ["IDLE", GAVE_UP, *[other] * FOR_HOURS]
    suite, _ = fake_suite(suite_transport, statuses, hook=console.note_url)

    run([big(tmp_path)], suite, clock=console)

    err = capsys.readouterr().err
    assert console.now == 4 * 15 + 15 + 300
    assert err.count("stopped following") == 1
    assert err.count("could not confirm the end") == 1


def test_late_done_of_this_install_confirms_it(
    tmp_path: Path, suite_transport: SuiteTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    suite, _ = fake_suite(suite_transport, ["IDLE", GAVE_UP, "IDLE", f"DONE:{CID}"])

    run([big(tmp_path)], suite)

    assert "could not confirm" not in capsys.readouterr().err


@pytest.mark.parametrize("lost_polls", [range(2, 999), [22]])
def test_whole_pkg_is_enough_when_the_suite_does_not_answer_at_the_end(
    tmp_path: Path, suite_transport: SuiteTransport, lost_polls: Collection[int]
) -> None:
    console = Console(WHOLE)
    lost = lose_the_suite(lost_polls)

    def hook(request: httpx.Request) -> None:
        console.note_url(request)
        lost(request)

    suite, _ = fake_suite(suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=hook)

    run([big(tmp_path)], suite, clock=console)

    assert console.now == 15 + 15 + 300


def test_whole_pkg_is_enough_when_the_suite_dies_without_a_word(
    tmp_path: Path, suite_transport: SuiteTransport, capsys: pytest.CaptureFixture[str]
) -> None:
    console = Console(WHOLE)
    lost = lose_the_suite(range(2, 999))

    def hook(request: httpx.Request) -> None:
        console.note_url(request)
        lost(request)

    suite, _ = fake_suite(suite_transport, ["IDLE", PROGRESS], hook=hook)

    run([big(tmp_path)], suite, clock=console)

    assert console.now == 15 + 15 + 300
    assert "could not confirm the end" in capsys.readouterr().err


def test_only_the_progress_of_the_transfer_counts_as_downloaded(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    """Until it knows the size, the Suite sends the progress of the promotion."""
    statuses = ["IDLE", "PROGRESS:promoting:100", *[GAVE_UP] * FOR_HOURS]
    suite, _ = fake_suite(suite_transport, statuses)

    assert "at 0%" in str(failure([big(tmp_path)], suite))


def test_console_that_goes_away_after_the_suite_gave_up_exits_12(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    """Only polls without an answer count as `no answer`: 10 with one came before."""
    clock = Clock()
    lost = lose_the_suite(range(11, 999))
    suite, _ = fake_suite(suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=lost)

    error = failure([big(tmp_path)], suite, clock=clock)

    assert error.code == ExitCode.NETWORK
    assert "no answer for 5 min" in str(error)
    assert clock.now == 11 * 15 + 300


def test_chain_goes_on_after_an_unconfirmed_install(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    console = Console(WHOLE, *[None] * 21, WHOLE)
    pkgs = [big(tmp_path), big(tmp_path, "b.pkg")]
    forge = FakeForge({"a.pkg": CID, "b.pkg": CID2})
    suite, seen = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    run(pkgs, suite, forge, clock=console)

    submitted = [r.url.params["arg"] for r in seen if r.url.params["cmd"] == "install"]
    assert [CID in submitted[0], CID2 in submitted[1]] == [True, True]


def test_timeout_mins_still_ends_an_unwatched_install(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    console = Console(*[FIRST_HALF] * 99)
    suite, _ = fake_suite(
        suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS], hook=console.note_url
    )

    error = failure([big(tmp_path)], suite, clock=console, timeout_mins=10)

    assert (error.code, console.now) == (ExitCode.TIMEOUT, 600)


def test_keep_serving_holds_after_the_console_stops_reading(
    tmp_path: Path, suite_transport: SuiteTransport
) -> None:
    held: list[bool] = []

    def wait() -> None:
        held.append(True)
        raise KeyboardInterrupt

    suite, _ = fake_suite(suite_transport, ["IDLE", *[GAVE_UP] * FOR_HOURS])
    options: dict[str, Any] = {"wait": wait, "keep_serving": True}

    assert failure([big(tmp_path)], suite, **options).code == ExitCode.INSTALL_ERROR
    assert held == [True]


@pytest.mark.parametrize(
    ("statuses", "headline"),
    [([f"DONE:{CID}"], "INSTALLED"), ([GAVE_UP] * 99, "SENT")],
)
def test_receipt_claims_installed_only_when_the_suite_confirms_it(
    tmp_path: Path,
    suite_transport: SuiteTransport,
    capsys: pytest.CaptureFixture[str],
    fake_tty: Any,
    statuses: list[str],
    headline: str,
) -> None:
    fake_tty()
    console = Console(WHOLE)
    suite, _ = fake_suite(suite_transport, ["IDLE", *statuses], hook=console.note_url)

    run([big(tmp_path)], suite, conf=cfg(animations=False), clock=console)

    out = capsys.readouterr().out
    shown = [word for word in ("INSTALLED", "SENT") if f"{word}  " in out]
    assert shown == [headline]
