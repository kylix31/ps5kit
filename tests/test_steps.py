import re
import signal
import subprocess
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from ps5kit import ExitCode, Ps5kitError, cli, config, elfldr, recover, steps, ui
from ps5kit.steps import Steps

CURSOR = re.compile(r"\x1b\[\?25[hl]")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


class Recorder:
    def __init__(self) -> None:
        self.labels: list[str] = []

    def __call__(self, label: str) -> AbstractContextManager[None]:
        self.labels.append(label)
        return nullcontext()


def permanent(output: str) -> list[str]:
    plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", output).replace("\r", "\n")
    return [line for line in plain.splitlines() if re.match(r" (ok|XX)  ", line)]


def test_steps_print_one_permanent_line_each(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)
    clock = Clock()

    with Steps(animations=True, monotonic=clock.monotonic) as checklist:
        with checklist.step("console answers ping"):
            clock.now = 72
        with checklist.step("port 9021 open"):
            clock.now = 118

    out = capsys.readouterr().out
    assert " ..  console answers ping" in ui.strip(out)
    assert permanent(out) == [
        " ok  console answers ping      01:12",
        " ok  port 9021 open            01:58",
    ]
    assert CURSOR.findall(out)[-1] == "\x1b[?25h"


def test_failed_step_is_marked(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    with (
        pytest.raises(Ps5kitError),
        Steps(animations=True, monotonic=Clock().monotonic) as checklist,
        checklist.step("port 9021 open"),
    ):
        raise Ps5kitError("never opened", ExitCode.PANIC)

    assert permanent(capsys.readouterr().out) == [
        " XX  port 9021 open            00:00"
    ]


def test_interrupted_step_leaves_no_verdict(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    with (
        pytest.raises(KeyboardInterrupt),
        Steps(animations=True) as checklist,
        checklist.step("port 9021 open"),
    ):
        raise KeyboardInterrupt

    out = capsys.readouterr().out
    assert permanent(out) == []
    assert CURSOR.findall(out)[-1] == "\x1b[?25h"


@pytest.mark.parametrize("animations", [True, False])
def test_steps_are_silent_when_piped(
    capsys: pytest.CaptureFixture[str], animations: bool
) -> None:
    before = signal.getsignal(signal.SIGTERM)

    with (
        Steps(animations=animations) as checklist,
        checklist.step("console answers ping"),
    ):
        checklist.note("x")
        assert signal.getsignal(signal.SIGTERM) is before

    assert capsys.readouterr() == ("", "x\n")


def test_switch_off_keeps_the_plain_log(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    with Steps(animations=False) as checklist, checklist.step("console answers ping"):
        checklist.note("waiting for ping (1)")

    assert capsys.readouterr() == ("", "waiting for ping (1)\n")


@pytest.mark.parametrize("verbose", [True, False])
def test_notes_need_verbose_while_the_checklist_is_on(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str], verbose: bool
) -> None:
    fake_tty(stderr=True)

    with Steps(animations=True, verbose=verbose) as checklist:
        with checklist.step("console answers ping"):
            checklist.note("during")
        checklist.note("between")

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert ("during" in text, "between" in text) == (verbose, verbose)
    assert len(permanent(captured.out)) == 1


def test_notes_reach_a_redirected_stderr(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    with Steps(animations=True) as checklist, checklist.step("console answers ping"):
        checklist.note("during")

    captured = capsys.readouterr()
    assert captured.err == "during\n"
    assert "during" not in captured.out


def test_drawing_error_does_not_stop_the_step(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty(stderr=True)
    monkeypatch.setattr(steps, "Live", Mock(side_effect=RuntimeError("no line")))
    ran: list[str] = []

    with Steps(animations=True) as checklist, checklist.step("console answers ping"):
        checklist.note("waiting for ping (1)")
        ran.append("body")

    assert ran == ["body"]
    assert capsys.readouterr().err == "waiting for ping (1)\n"


def test_sigterm_becomes_interrupt_when_animated(
    fake_tty: Callable[..., None],
) -> None:
    fake_tty(stderr=True)
    before = signal.getsignal(signal.SIGTERM)

    with Steps(animations=True):
        inside = signal.getsignal(signal.SIGTERM)

    assert inside is not before
    assert signal.getsignal(signal.SIGTERM) is before


def test_bootstrap_labels_in_order(tmp_path: Path) -> None:
    payload = tmp_path / "payload.elf"
    payload.write_bytes(b"elf")
    cfg = config.Config(host="10.0.0.2", suite_elf=payload, kstuff_elf=payload)
    recorder = Recorder()

    elfldr.bootstrap(
        cfg,
        ping=lambda host: True,
        tcp_open=lambda host, port: True,
        send=lambda host, path: 3,
        sleep=lambda seconds: None,
        step=recorder,
    )

    assert recorder.labels == [
        "payload files found",
        "port 9021 open",
        "Suite payload sent",
        "port 9113 open",
        "kstuff payload sent",
        "console still up",
    ]


def test_recover_label() -> None:
    recorder = Recorder()

    recover.recover(
        config.Config(host="10.0.0.2"),
        rebootstrap=False,
        bootstrap=Mock(),
        ping=lambda host: True,
        step=recorder,
    )

    assert recorder.labels == ["console answers ping"]


def test_recover_instructions_stay_visible(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty(stderr=True)

    with Steps(animations=True) as checklist:
        recover.recover(
            config.Config(host="10.0.0.2"),
            rebootstrap=False,
            bootstrap=Mock(),
            ping=Mock(side_effect=[False, True]),
            sleep=lambda seconds: None,
            trace=checklist.note,
            step=checklist.step,
        )

    captured = capsys.readouterr()
    assert "Open the User's Guide" in captured.err
    assert "waiting for ping" not in captured.out + captured.err


@pytest.mark.parametrize("args", [["bootstrap"], ["recover", "--rebootstrap"]])
def test_verbose_reaches_the_checklist(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
) -> None:
    fake_tty(stderr=True)
    config.set_value("ps5.host", "10.0.0.2")
    ping = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", ping)

    def bootstrap(cfg: config.Config, **kwargs: Any) -> None:
        with kwargs["step"]("port 9021 open"):
            kwargs["trace"]("payload paths OK")

    monkeypatch.setattr(elfldr, "bootstrap", bootstrap)

    cli.app([*args, "--verbose"], standalone_mode=False)

    captured = capsys.readouterr()
    assert "payload paths OK" in captured.out + captured.err
    assert "port 9021 open" in captured.out


@pytest.mark.parametrize("animations", ["true", "false"])
@pytest.mark.parametrize(
    ("args", "labels"),
    [
        (["bootstrap"], ["port 9021 open"]),
        (["recover", "--rebootstrap"], ["console answers ping", "port 9021 open"]),
    ],
)
def test_commands_show_the_checklist_unless_switched_off(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    labels: list[str],
    animations: str,
) -> None:
    fake_tty(stderr=True)
    config.set_value("ps5.host", "10.0.0.2")
    config.set_value("ui.animations", animations)
    ping = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", ping)

    def bootstrap(cfg: config.Config, **kwargs: Any) -> None:
        with kwargs["step"]("port 9021 open"):
            kwargs["trace"]("payload paths OK")

    monkeypatch.setattr(elfldr, "bootstrap", bootstrap)

    cli.app(args, standalone_mode=False)

    captured = capsys.readouterr()
    shown = [line[5:].rsplit(maxsplit=1)[0] for line in permanent(captured.out)]
    assert shown == (labels if animations == "true" else [])
    assert ("payload paths OK" in captured.err) == (animations == "false")
