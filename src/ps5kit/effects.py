"""The splash and the fireworks. Neither is the job, so both give up quietly."""

import contextlib
import shutil
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from rich.cells import cell_len
from rich.console import Console

from ps5kit import signals, ui
from ps5kit.job import MIN_COLUMNS

if TYPE_CHECKING:
    from terminaltexteffects.engine.base_effect import BaseEffect

BANNER = r"""
             ____   _     _  _
 _ __   ___ | ___| | | __(_)| |_
| '_ \ / __||___ \ | |/ /| || __|
| |_) |\__ \ ___) ||   < | || |_
| .__/ |___/|____/ |_|\_\|_| \__|
|_|
""".strip("\n")

_FPS = 30
_SPLASH_SECS = 0.8
_FIREWORKS_SECS = 1.3
_GRACE_SECS = 0.1
_COMPUTE_SECS = 0.5
_SKY_COLUMNS = 60
_SKY_ROWS = 6
_READABLE_ON_ANY_BACKGROUND = "#0095a8"


def sample(frames: Sequence[str], count: int) -> list[str]:
    if len(frames) <= count:
        return list(frames)
    last = len(frames) - 1
    return [frames[index * last // (count - 1)] for index in range(count)]


def splash(
    *,
    animations: bool,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    began = monotonic()
    wide = shutil.get_terminal_size().columns >= MIN_COLUMNS
    if not (animations and ui.interactive() and wide and _fits(BANNER)):
        return
    with (
        contextlib.suppress(Exception, KeyboardInterrupt),
        signals.hangup_as_interrupt(),
    ):
        from terminaltexteffects.effects.effect_decrypt import Decrypt

        _play(Decrypt(BANNER), _SPLASH_SECS, began, monotonic, sleep)


def fireworks(
    text: str,
    *,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """False means the text is not on screen and the caller has to print it."""
    began = monotonic()
    if not _fits(text):
        return False
    with contextlib.suppress(Exception):
        from terminaltexteffects.effects.effect_fireworks import Fireworks
        from terminaltexteffects.utils.graphics import Color

        effect = Fireworks(text)
        look = effect.effect_config
        look.launch_delay = 0
        look.firework_volume = 0.15
        look.explode_distance = 0.2
        look.final_gradient_stops = (Color(_READABLE_ON_ANY_BACKGROUND),)
        columns, rows = shutil.get_terminal_size()
        lines = text.splitlines()
        canvas = effect.terminal_config
        canvas.canvas_width = min(columns, max(_SKY_COLUMNS, *map(len, lines)))
        canvas.canvas_height = min(rows - 1, len(lines) + _SKY_ROWS)
        return _play(effect, _FIREWORKS_SECS, began, monotonic, sleep)
    return False


def _fits(text: str) -> bool:
    """The library counts letters, not cells, so wide letters would break its canvas."""
    columns, rows = shutil.get_terminal_size()
    lines = text.splitlines()
    narrow = all(cell_len(line) == len(line) <= columns for line in lines)
    return narrow and len(lines) < rows


def _play(
    effect: "BaseEffect[Any]",
    seconds: float,
    began: float,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    """At its own pace an effect takes 10 s or more, nearly all of it sleep.

    A long text also takes seconds to compute, so False means it was given up unseen.
    """
    console = Console()
    colors = console.color_system
    effect.terminal_config.frame_rate = 0
    effect.terminal_config.xterm_colors = colors == "256"
    effect.terminal_config.no_color = console.no_color or colors not in (
        "256",
        "truecolor",
    )
    frames: list[str] = []
    for frame in effect:
        if monotonic() - began > _COMPUTE_SECS:
            return False
        frames.append(frame)
    frames = sample(frames, round(seconds * _FPS))
    with effect.terminal_output() as terminal:
        with contextlib.suppress(KeyboardInterrupt):
            for frame in frames[:-1]:
                if monotonic() - began >= seconds + _GRACE_SECS:
                    break
                terminal.print(frame)
                sleep(1 / _FPS)
        terminal.print(frames[-1])
    return True
