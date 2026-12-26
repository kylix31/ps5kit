import re
import signal
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from ps5kit import ExitCode, Ps5kitError, job
from ps5kit.job import Job, Result, receipt, remaining, sky

AT = datetime(2026, 12, 26, 3, 12)
GIB = 1024**3
TITLE = re.compile(r"\x1b\]0;(.*?)\x07")
CSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.naps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.naps.append(seconds)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def make_job(clock: Clock, *names: str, **options: Any) -> Job:
    seams: dict[str, Any] = {
        "animations": True,
        "monotonic": clock.monotonic,
        "now": lambda: AT,
        "sleep": clock.sleep,
    }
    return Job("install", names or ("a.pkg",), **{**seams, **options})


def succeed(work: Job, clock: Clock, seconds: float = 0) -> None:
    with work:
        work.start()
        work.draw("transferring", 42)
        clock.now += seconds
        work.done(size=GIB)


def fail(work: Job, clock: Clock, seconds: float = 0) -> Ps5kitError:
    with pytest.raises(Ps5kitError) as excinfo, work:
        work.start()
        work.draw("transferring", 42)
        clock.now += seconds
        work.error("boom")
        raise Ps5kitError("install failed", ExitCode.INSTALL_ERROR)
    return excinfo.value


def bells(output: str) -> int:
    return TITLE.sub("", output).count("\x07")


def test_sky_puts_the_ship_at_the_real_percentage() -> None:
    assert sky(0, 50, 0).index("=>") == 0
    assert sky(40, 50, 0).index("=>") + 2 == 20
    assert sky(100, 50, 0).endswith("=>")


@pytest.mark.parametrize("pct", [-5, 0, 1, 99, 100, 250])
def test_sky_is_always_one_full_row(pct: int) -> None:
    assert len(sky(pct, 50, 7)) == 50
    assert sky(pct, 50, 7).count("=>") == 1


def test_sky_drifts_with_the_clock() -> None:
    assert sky(40, 50, 0) != sky(40, 50, 1)


def test_remaining_is_unknown_at_the_edges() -> None:
    assert remaining(780, 40) == pytest.approx(1170)
    assert [remaining(60, pct) for pct in (-1, 0, 1, 100, 250)] == [None] * 5


def test_receipt_success() -> None:
    result = Result(
        "game.pkg", "done", 1980, 184 * GIB, next_command="ps5kit launch PPSA00000"
    )
    assert receipt("install", [result], AT) == (
        "INSTALLED  game.pkg\n"
        "  184.0 GiB in 33 min, 95.2 MiB/s average\n"
        "  finished at 03:12\n"
        "  next: ps5kit launch PPSA00000"
    )


def test_receipt_does_not_claim_an_unconfirmed_install() -> None:
    result = Result("game.pkg", "done", 60, GIB, confirmed=False)
    assert receipt("install", [result], AT).startswith("SENT  game.pkg\n")


def test_receipt_failure_lists_reason_and_the_rest() -> None:
    results = [
        Result(
            "game.pkg", "stopped", 780, pct=40, errors=("ERROR:0x80EE0001", "a hint")
        ),
        Result("update.pkg", "skipped"),
    ]
    assert receipt("install", results, AT) == (
        "STOPPED AT 40%  game.pkg\n"
        "  at 03:12, after 13 min\n"
        "  ERROR:0x80EE0001\n"
        "  a hint\n"
        "  not attempted: update.pkg"
    )


def test_receipt_convert_has_no_rate() -> None:
    result = Result(
        "out.pkg", "done", 1980, 184 * GIB, next_command="ps5kit install out.pkg"
    )
    assert receipt("convert", [result], AT).splitlines()[:2] == [
        "CONVERTED  out.pkg",
        "  184.0 GiB in 33 min",
    ]


def test_receipt_for_several_pkgs_finishes_once_without_a_next_step() -> None:
    results = [
        Result(name, "done", 60, GIB, next_command="ps5kit launch PPSA00000")
        for name in ("a.pkg", "b.pkg")
    ]
    text = receipt("install", results, AT)
    assert text.count("INSTALLED  ") == 2
    assert text.count("finished at") == 1
    assert "next:" not in text


def test_receipt_without_a_percentage() -> None:
    result = Result("game.pkg", "stopped", 5, errors=("gate blocked",))
    assert receipt("install", [result], AT).startswith("STOPPED  game.pkg\n")


def test_receipt_keeps_each_text_on_its_own_line() -> None:
    result = Result("a\r\nb.pkg", "stopped", 5, errors=("x\ny",))
    assert receipt("install", [result], AT).splitlines() == [
        "STOPPED  a b.pkg",
        "  at 03:12, after 5 s",
        "  x y",
    ]


def test_piped_success_prints_only_progress_lines(
    clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    succeed(make_job(clock), clock, seconds=61)

    captured = capsys.readouterr()
    assert captured.out == "transferring: 42%\n"
    assert captured.err == ""


def test_piped_failure_matches_today(
    clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    error = fail(make_job(clock, "a.pkg", "b.pkg"), clock, seconds=61)

    captured = capsys.readouterr()
    assert captured.err == "boom\nnot attempted: b.pkg\n"
    assert captured.out == "transferring: 42%\n"
    assert error.shown is False


def test_failure_before_any_progress_has_no_receipt(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock, "a.pkg", "b.pkg")
    with pytest.raises(Ps5kitError) as excinfo, work:
        work.start()
        work.error("boom")
        raise Ps5kitError("refused")

    captured = capsys.readouterr()
    assert "STOPPED" not in captured.out
    assert captured.err == "boom\nnot attempted: b.pkg\n"
    assert excinfo.value.shown is False


def test_success_without_any_progress_still_gets_a_receipt(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock)
    with work:
        work.start()
        work.done(size=GIB)

    assert "INSTALLED  a.pkg" in capsys.readouterr().out


def test_failure_receipt_replaces_the_error_on_a_shared_terminal(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    error = fail(make_job(clock, "a.pkg", "b.pkg"), clock)

    captured = capsys.readouterr()
    assert "STOPPED AT 42%  a.pkg" in captured.out
    assert captured.out.count("boom") == 1
    assert captured.out.count("not attempted: b.pkg") == 1
    assert captured.err == ""
    assert error.shown is True


def test_receipt_uses_the_exception_when_no_error_came_first(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock)
    with pytest.raises(Ps5kitError), work:
        work.start()
        work.draw("transferring", 42)
        raise Ps5kitError("timed out after 1800s", ExitCode.TIMEOUT)

    assert "  timed out after 1800s\n" in capsys.readouterr().out


def test_long_success_rings_once(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    finales: list[str] = []
    work = make_job(clock, celebrate=lambda text: bool(finales.append(text)))

    succeed(work, clock, seconds=61)

    out = capsys.readouterr().out
    assert "INSTALLED  a.pkg" in out
    assert bells(out) == 1
    assert len(finales) == 1


def test_finale_replaces_the_static_receipt(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    succeed(make_job(clock, celebrate=lambda _: True), clock, seconds=61)

    assert "INSTALLED" not in capsys.readouterr().out


def test_long_failure_rings_three_times(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    fail(make_job(clock, celebrate=pytest.fail), clock, seconds=61)

    assert bells(capsys.readouterr().out) == 3
    assert clock.naps == [0.3, 0.3]


def test_short_job_is_silent(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    succeed(make_job(clock, celebrate=pytest.fail), clock, seconds=60)

    out = capsys.readouterr().out
    assert "INSTALLED  a.pkg" in out
    assert bells(out) == 0


def test_animations_off_is_static(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock, animations=False, celebrate=pytest.fail)

    succeed(work, clock, seconds=61)

    out = capsys.readouterr().out
    assert "INSTALLED  a.pkg" in out
    assert "42%" in out
    assert not any(mark in out for mark in ("\x1b]", "\x07", "=>"))


def test_narrow_terminal_uses_the_bar(
    clock: Clock,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True, columns=39)

    succeed(make_job(clock), clock)

    out = capsys.readouterr().out
    assert "=>" not in out
    assert "INSTALLED  a.pkg" in out


def test_ship_shows_stage_elapsed_and_time_left(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock)
    with work:
        work.start()
        clock.now = 780
        work.draw("transferring", 40)
        work.done()

    out = capsys.readouterr().out
    assert "=>" in out
    assert "40%" in out
    assert "transferring   13 min elapsed   about 19 min left" in out


def test_title_follows_the_job_without_naming_the_file(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    succeed(make_job(clock), clock)
    assert TITLE.findall(capsys.readouterr().out) == [
        "42% - ps5kit install",
        "done - ps5kit install",
    ]

    fail(make_job(clock), clock)
    assert TITLE.findall(capsys.readouterr().out)[-1] == (
        "stopped at 42% - ps5kit install"
    )


def test_out_of_range_percentages_keep_the_ship_on_screen(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock)
    with work:
        work.start()
        for pct in (90, 10, 250, -5):
            clock.now += 15
            work.draw("compress", pct)
        work.done()

    out = capsys.readouterr().out
    assert "=>" in out
    assert TITLE.findall(out)[:4] == [
        f"{pct}% - ps5kit install" for pct in (90, 10, 100, 0)
    ]
    assert "compress: " not in out


def test_notes_show_until_the_first_percentage_of_each_pkg(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock, "a.pkg", "b.pkg")
    with work:
        for _ in range(2):
            work.start()
            work.note("[15s] IDLE")
            work.draw("transferring", 42)
            work.note("[30s] DONE")
            work.done()

    captured = capsys.readouterr()
    assert captured.err == "[15s] IDLE\n[15s] IDLE\n"
    assert "[30s]" not in captured.out


def test_notes_stop_at_the_first_percentage_when_only_stdout_is_piped(
    clock: Clock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    work = make_job(clock)
    with work:
        work.start()
        work.note("[15s] IDLE")
        work.draw("transferring", 42)
        work.note("[30s] DONE")
        work.done()

    assert capsys.readouterr() == ("transferring: 42%\n", "[15s] IDLE\n")


@pytest.mark.parametrize("verbose", [True, False])
def test_detail_lines_leave_the_ship_and_the_receipt_alone(
    clock: Clock,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    verbose: bool,
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock, verbose=verbose)
    with work:
        work.start()
        work.draw("transferring", 42)
        work.detail("GET /a.pkg -> 206")
        work.done(size=GIB)

    captured = capsys.readouterr()
    assert ("GET /a.pkg -> 206" in captured.out) == verbose
    assert "=>" in captured.out
    assert "INSTALLED  a.pkg" in captured.out


def test_notes_reach_a_redirected_stderr(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()
    work = make_job(clock)
    with work:
        work.start()
        work.draw("transferring", 42)
        work.note("[15s] poll")
        work.done()

    captured = capsys.readouterr()
    assert captured.err == "[15s] poll\n"
    assert "poll" not in captured.out


def test_redirected_stderr_still_gets_errors(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()
    error = fail(make_job(clock, "a.pkg", "b.pkg"), clock)

    captured = capsys.readouterr()
    assert captured.err == "boom\nnot attempted: b.pkg\n"
    assert "  boom\n" in captured.out
    assert error.shown is False


def test_drawing_error_falls_back_to_plain_output(
    clock: Clock,
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)

    def broken(*_: object) -> str:
        raise RuntimeError("no sky")

    monkeypatch.setattr(job, "sky", broken)
    work = make_job(clock)
    with work:
        work.start()
        work.draw("transferring", 42)
        work.note("[15s] poll")
        work.draw("transferring", 42)
        work.draw("transferring", 43)
        work.done()

    captured = capsys.readouterr()
    text = CSI.sub("", TITLE.sub("", captured.out)).replace("\r", "")
    assert [line for line in text.splitlines() if "transferring" in line] == [
        "transferring: 42%",
        "transferring: 43%",
    ]
    assert TITLE.findall(captured.out)[1] == "43% - ps5kit install"
    assert "INSTALLED  a.pkg" in captured.out
    assert captured.err == ""


def test_ctrl_c_in_the_finale_keeps_success(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    def interrupted(_: str) -> bool:
        raise KeyboardInterrupt

    succeed(make_job(clock, celebrate=interrupted), clock, seconds=61)

    assert "INSTALLED  a.pkg" in capsys.readouterr().out


def test_ctrl_c_during_the_bells_keeps_the_failure(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    def interrupted(_: float) -> None:
        raise KeyboardInterrupt

    error = fail(make_job(clock, sleep=interrupted), clock, seconds=61)

    assert error.code == ExitCode.INSTALL_ERROR
    assert "STOPPED AT 42%" in capsys.readouterr().out


def test_interrupt_leaves_no_receipt_and_restores_cursor(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    work = make_job(clock, "a.pkg", "b.pkg")
    with pytest.raises(KeyboardInterrupt), work:
        work.start()
        work.draw("transferring", 42)
        clock.now += 61
        raise KeyboardInterrupt

    captured = capsys.readouterr()
    assert "STOPPED" not in captured.out
    assert "not attempted" not in captured.out + captured.err
    assert bells(captured.out) == 0
    assert re.findall(r"\x1b\[\?25[hl]", captured.out)[-1] == "\x1b[?25h"
    assert TITLE.findall(captured.out)[-1] == "stopped at 42% - ps5kit install"


def handler_inside(work: Job) -> object:
    with work:
        work.start()
        inside = signal.getsignal(signal.SIGTERM)
        work.done()
    return inside


def test_sigterm_becomes_interrupt_when_animated(
    clock: Clock, fake_tty: Callable[..., None]
) -> None:
    fake_tty(stderr=True)
    before = signal.getsignal(signal.SIGTERM)

    inside = handler_inside(make_job(clock))

    assert inside is not before
    assert signal.getsignal(signal.SIGTERM) is before


@pytest.mark.parametrize("animations", [True, False])
def test_sigterm_is_untouched_when_piped(clock: Clock, animations: bool) -> None:
    before = signal.getsignal(signal.SIGTERM)
    assert handler_inside(make_job(clock, animations=animations)) is before


@pytest.mark.parametrize("finish", [succeed, fail])
def test_hostile_name_is_literal(
    clock: Clock,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    finish: Callable[[Job, Clock], object],
) -> None:
    fake_tty(stderr=True)
    finish(make_job(clock, "[red]x\x1b]0;evil\x07" + "y" * 200), clock)

    out = capsys.readouterr().out
    assert "[red]x]0;evil" + "y" * 200 in out
    assert "\x1b]0;evil" not in out


def test_next_pkg_starts_on_a_clean_screen(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    with make_job(clock, "a.pkg", "b.pkg") as work:
        work.start()
        work.draw("transferring", 42)
        work.done()
        capsys.readouterr()

        work.start()
        between = capsys.readouterr().out
        work.note("inspected")
        work.draw("transferring", 7)
        work.done()

    assert "\x1b[?25h" in between
    captured = capsys.readouterr()
    assert captured.err == "inspected\n"
    assert "=>" in captured.out


def test_two_pkgs_keep_their_own_numbers_and_share_the_bell(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    with make_job(clock, "a.pkg", "b.pkg") as work:
        for seconds in (40, 30):
            work.start()
            work.draw("transferring", 99)
            clock.now += seconds
            work.done(size=GIB)

    out = CSI.sub("", capsys.readouterr().out)
    assert "INSTALLED  a.pkg\n  1.0 GiB in 40 s, 25.6 MiB/s average\n" in out
    assert "INSTALLED  b.pkg\n  1.0 GiB in 30 s, 34.1 MiB/s average\n" in out
    assert bells(out) == 1


def test_second_pkg_failing_early_keeps_the_first_on_the_receipt(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    with (
        pytest.raises(Ps5kitError),
        make_job(clock, "a.pkg", "b.pkg", "c.pkg") as work,
    ):
        work.start()
        work.draw("transferring", 99)
        work.done(size=GIB)
        work.start()
        raise Ps5kitError("refused")

    out = CSI.sub("", capsys.readouterr().out)
    assert "INSTALLED  a.pkg\n" in out
    assert "STOPPED  b.pkg\n" in out
    assert "  refused\n  not attempted: c.pkg\n" in out


def test_ship_and_bar_follow_the_percentage(
    clock: Clock, fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    noses: list[int] = []
    with make_job(clock) as work:
        work.start()
        for pct in (10, 50, 90):
            work.draw("transferring", pct)
            capsys.readouterr()
            assert work._live is not None
            work._live.refresh()
            frame = TITLE.sub("", CSI.sub("", capsys.readouterr().out))
            ship = next(line for line in frame.splitlines() if "=>" in line)
            noses.append(ship.index("=>") + 2)
            assert f"  {pct}%" in frame
        work.done()

    assert noses == [6, 30, 54]


@pytest.mark.parametrize("seconds", [61, 60])
def test_long_failure_without_progress_still_rings(
    clock: Clock,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    seconds: int,
) -> None:
    fake_tty(stderr=True)
    with pytest.raises(Ps5kitError), make_job(clock) as work:
        work.start()
        clock.now += seconds
        raise Ps5kitError("timed out", ExitCode.TIMEOUT)

    out = capsys.readouterr().out
    assert bells(out) == (3 if seconds > 60 else 0)
    assert "STOPPED" not in out


@pytest.mark.parametrize("ending", [succeed, fail])
def test_receipt_and_bell_survive_a_terminal_that_cannot_encode_them(
    clock: Clock,
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    ending: Callable[..., object],
) -> None:
    fake_tty(stderr=True)
    latin = {"encoding": "iso-8859-1"}
    sys.stdout.reconfigure(**latin)  # type: ignore[attr-defined]
    sys.stderr.reconfigure(**latin, errors="backslashreplace")  # type: ignore[attr-defined]

    ending(make_job(clock, "\u0142.pkg", "b.pkg"), clock, seconds=61)

    captured = capsys.readouterr()
    receipt_line = "INSTALLED  " if ending is succeed else "STOPPED AT 42%  "
    assert f"{receipt_line}\\u0142.pkg\n" in captured.err
    assert ("  boom\n  not attempted: b.pkg\n" in captured.err) == (ending is fail)
    assert bells(captured.out) == (1 if ending is succeed else 3)


def test_receipt_omits_a_next_command_that_cleaning_would_change() -> None:
    result = Result("a.pkg", "done", 5, next_command="ps5kit install 'a\udce7.pkg'")
    assert "next:" not in receipt("convert", [result], AT)
