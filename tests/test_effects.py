import itertools
import re
import subprocess
import sys
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from terminaltexteffects.effects import effect_fireworks

from ps5kit import cli, config, effects, ui
from ps5kit.effects import BANNER, fireworks, sample, splash

RECEIPT = "INSTALLED  game.pkg\n  184.0 GiB in 33 min\n  finished at 03:12"
FRAME = "\x1b8"


class Clock:
    """`step` replaces the requested pause, to imitate a terminal that lags."""

    def __init__(self, step: float | None = None) -> None:
        self.now = 0.0
        self.step = step

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds if self.step is None else self.step


def seams(clock: Clock) -> dict[str, Any]:
    return {"monotonic": clock.monotonic, "sleep": clock.sleep}


def last_frame(output: str) -> str:
    return ui.strip(output.rsplit(FRAME, 1)[1])


def test_sample_is_even_and_keeps_the_last_frame() -> None:
    frames = [str(index) for index in range(546)]
    picked = sample(frames, 24)
    assert len(picked) == 24
    assert picked[0] == "0"
    assert picked[-1] == "545"
    assert sample(frames[:5], 24) == frames[:5]


def test_banner_fits_the_narrowest_supported_terminal() -> None:
    lines = BANNER.splitlines()
    assert len(lines) <= 6
    assert max(map(len, lines)) <= 38
    assert BANNER.isascii()


def test_splash_decrypts_the_banner_within_a_second(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()
    clock = Clock()

    splash(animations=True, **seams(clock))

    out = capsys.readouterr().out
    assert out.count(FRAME) > 10
    assert all(line in last_frame(out) for line in BANNER.splitlines())
    assert clock.now <= 1
    assert re.findall(r"\x1b\[\?25[hl]", out)[-1] == "\x1b[?25h"


def test_splash_is_silent_when_piped(capsys: pytest.CaptureFixture[str]) -> None:
    splash(animations=True)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(("animations", "columns"), [(False, 80), (True, 39)])
def test_splash_needs_a_wide_terminal_and_the_switch(
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    animations: bool,
    columns: int,
) -> None:
    fake_tty(columns=columns)
    splash(animations=animations)
    assert capsys.readouterr().out == ""


def test_splash_stops_at_the_time_limit(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    splash(animations=True, **seams(Clock(step=0.5)))

    out = capsys.readouterr().out
    assert out.count(FRAME) <= 3
    assert all(line in last_frame(out) for line in BANNER.splitlines())


def test_splash_ctrl_c_jumps_to_the_last_frame(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    splash(animations=True, sleep=Mock(side_effect=KeyboardInterrupt))

    out = capsys.readouterr().out
    assert out.count(FRAME) == 2
    assert all(line in last_frame(out) for line in BANNER.splitlines())


def test_fireworks_settle_into_the_receipt_in_time(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()
    clock = Clock()

    assert fireworks(RECEIPT, **seams(clock)) is True

    out = capsys.readouterr().out
    assert out.count(FRAME) > 10
    assert all(line in last_frame(out) for line in RECEIPT.splitlines())
    assert clock.now <= 1.5


@pytest.mark.parametrize(
    "text",
    ["x" * 81, "line\n" * 60, "INSTALLED  \u30b2\u30fc\u30e0.pkg"],
    ids=["too wide", "too tall", "double-width letters"],
)
def test_fireworks_decline_text_that_does_not_fit(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str], text: str
) -> None:
    fake_tty()
    assert fireworks(text) is False
    assert capsys.readouterr().out == ""


def test_fireworks_decline_on_a_library_error(
    fake_tty: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_tty()
    broken = Mock(side_effect=RuntimeError("no sparks"))
    monkeypatch.setattr(effect_fireworks, "Fireworks", broken)
    assert fireworks(RECEIPT) is False
    assert broken.called


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"COLORTERM": "truecolor"}, "\x1b[38;2;"),
        ({"COLORTERM": "", "TERM": "xterm-256color"}, "\x1b[38;5;"),
        ({"COLORTERM": ""}, None),
        ({"COLORTERM": "truecolor", "NO_COLOR": "1"}, None),
    ],
    ids=["truecolor", "256 colors", "16 colors", "NO_COLOR"],
)
def test_effects_use_the_colors_the_terminal_has(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    env: dict[str, str],
    expected: str | None,
) -> None:
    fake_tty()
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    splash(animations=True, **seams(Clock()))

    out = capsys.readouterr().out
    assert FRAME in out
    assert set(re.findall(r"\x1b\[38;[25];", out)) == ({expected} - {None})


@pytest.mark.parametrize(
    ("args", "switch", "expected"),
    [([], "true", [True]), ([], "false", [False]), (["config", "get"], "true", [])],
)
def test_main_plays_the_splash_only_without_arguments(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    switch: str,
    expected: list[bool],
) -> None:
    config.set_value("ui.animations", switch)
    played: list[bool] = []
    monkeypatch.setattr(
        effects, "splash", lambda *, animations: played.append(animations)
    )
    monkeypatch.setattr(sys, "argv", ["ps5kit", *args])

    with pytest.raises(SystemExit) as caught:
        cli.main()

    assert played == expected
    assert caught.value.code == (0 if args else 2)
    assert args or "Usage" in capsys.readouterr().out


def test_bare_command_with_a_broken_config() -> None:
    path = config.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[ps5\n")

    done = subprocess.run(
        [sys.executable, "-m", "ps5kit"], capture_output=True, text=True, check=False
    )

    assert done.returncode == 2
    assert "Usage" in done.stdout
    assert "\x1b" not in done.stdout
    assert done.stderr == ""


def test_commands_do_not_import_the_library() -> None:
    code = "import sys, ps5kit.cli; print('terminaltexteffects' in sys.modules)"
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout == "False\n"


def test_effects_give_up_when_the_frames_take_too_long(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    """A receipt of many PKGs takes seconds to compute, on a blank screen."""
    fake_tty()
    ticks = itertools.count(step=0.01)

    assert fireworks(RECEIPT, monotonic=lambda: next(ticks)) is False

    assert capsys.readouterr().out == ""
    assert next(ticks) < 1
