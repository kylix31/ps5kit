"""What a long job shows while it runs, and the receipt it leaves for whoever comes back."""

import contextlib
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import TracebackType
from typing import Literal, Self

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.progress_bar import ProgressBar
from rich.table import Table
from rich.text import Text

from ps5kit import Ps5kitError, signals, ui

Command = Literal["install", "convert"]

MIN_COLUMNS = 40
_MAX_SCENE = 60
_PCT_COLUMNS = 6
_LONG_SECS = 60.0
_BELL_GAP_SECS = 0.3
_SHIP = "=>"
_PLANET = "##"
_STARS = "  .      .   '     .        *    .    "
_DONE = {"install": "INSTALLED", "convert": "CONVERTED"}
_UNCONFIRMED = "SENT"


@dataclass(frozen=True)
class Result:
    name: str
    state: Literal["done", "stopped", "skipped"]
    seconds: float = 0.0
    size: int | None = None
    pct: int | None = None
    errors: tuple[str, ...] = ()
    next_command: str | None = None
    confirmed: bool = True


def sky(pct: int, width: int, tick: int) -> str:
    nose = min(max(round(width * pct / 100), len(_SHIP)), width)
    start = tick % len(_STARS)
    stars = (_STARS * (width // len(_STARS) + 2))[start : start + width]
    row = stars[: -len(_PLANET)] + _PLANET
    return row[: nose - len(_SHIP)] + _SHIP + row[nose:]


def remaining(elapsed: float, pct: int) -> float | None:
    """The first percent is too coarse to extrapolate from."""
    return elapsed * (100 - pct) / pct if 1 < pct < 100 else None


def _line(text: str) -> str:
    """A line break in a file name or a console reply must not forge a receipt line."""
    return " ".join(ui.strip(text).splitlines())


def _cost(command: Command, result: Result) -> str:
    duration = ui.format_duration(result.seconds)
    if result.size is None:
        return f"in {duration}"
    cost = f"{ui.format_size(result.size)} in {duration}"
    if command == "convert" or result.seconds <= 0:
        return cost
    return f"{cost}, {ui.format_size(round(result.size / result.seconds))}/s average"


def receipt(command: Command, results: Sequence[Result], finished: datetime) -> str:
    """A next command that cleaning would alter is left out: a copy of it would fail."""
    clock = f"{finished:%H:%M}"
    lines: list[str] = []
    for result in results:
        name = _line(result.name)
        if result.state == "done":
            headline = _DONE[command] if result.confirmed else _UNCONFIRMED
            lines += [f"{headline}  {name}", f"  {_cost(command, result)}"]
        elif result.state == "stopped":
            at = "" if result.pct is None else f" AT {result.pct}%"
            lines += [
                f"STOPPED{at}  {name}",
                f"  at {clock}, after {ui.format_duration(result.seconds)}",
                *(f"  {_line(error)}" for error in result.errors),
            ]
        else:
            lines.append(f"  not attempted: {name}")
    if all(result.state == "done" for result in results):
        lines.append(f"  finished at {clock}")
    command_line = results[0].next_command if len(results) == 1 else None
    if command_line and _line(command_line) == command_line:
        lines.append(f"  next: {command_line}")
    return "\n".join(lines)


def _colored(text: str) -> Text:
    """Only headlines get a style; the text stays literal, never markup."""
    colored = Text()
    for line in text.splitlines(keepends=True):
        headline = "bold red" if line.startswith("STOPPED") else "bold green"
        colored.append(line, "" if line.startswith(" ") else headline)
    return colored


class Job:
    """Drives one `install` or `convert` run on screen.

    Drawing is best effort: any failure drops to plain lines and the job goes on.
    """

    def __init__(
        self,
        command: Command,
        names: Sequence[str],
        *,
        animations: bool,
        verbose: bool = False,
        celebrate: Callable[[str], bool] = lambda text: False,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._command: Command = command
        self._names = tuple(names)
        self._celebrate = celebrate
        self._monotonic = monotonic
        self._now = now
        self._sleep = sleep
        self.detail = ui.detail_sink(verbose)
        self._console = Console()
        self._interactive = ui.interactive()
        self._shared = self._interactive and sys.stderr.isatty()
        self._animated = animations and self._interactive
        self._ship = self._animated and self._console.width >= MIN_COLUMNS
        self._display = contextlib.ExitStack()
        self._signals = contextlib.ExitStack()
        self._write: Callable[[str, int], None] | None = None
        self._live: Live | None = None
        self._broken = False
        self._drawn = False
        self._began = self._started = monotonic()
        self._index = -1
        self._stage = ""
        self._pct: int | None = None
        self._title = ""
        self._last_plain = ""
        self._errors: tuple[str, ...] = ()
        self._results: tuple[Result, ...] = ()

    def __enter__(self) -> Self:
        self._began = self._started = self._monotonic()
        if self._animated:
            self._signals.enter_context(signals.hangup_as_interrupt())
        if not self._ship:
            self._write = self._display.enter_context(ui.progress())
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """The body already decided the outcome, so a late Ctrl+C only ends the show."""
        try:
            with contextlib.suppress(KeyboardInterrupt):
                self._close_display()
                if isinstance(error, Ps5kitError):
                    self._fail(error)
                elif error is None:
                    self._succeed()
                else:
                    self._stopped_title()
        finally:
            self._signals.close()

    @property
    def covers_stderr(self) -> bool:
        """The ship redraws over anything another process writes to this terminal."""
        return self._ship and self._shared

    def start(self) -> None:
        """The ship lands between PKGs, so the forge can write to the terminal itself."""
        if self._live is not None:
            self._close_display()
        self._index += 1
        self._started = self._monotonic()
        self._stage = ""
        self._pct = None

    def draw(self, stage: str, pct: int) -> None:
        self._pct = min(max(pct, 0), 100)
        if not self._interactive and self._write is not None:
            self._write(stage, pct)
            return
        self._drawn = True
        self._stage = _line(ui.render(stage).plain)
        self._set_title(f"{self._pct}%")
        painted = False
        if not self._broken:
            with contextlib.suppress(Exception):
                self._paint(stage)
                painted = not self._broken
        if not painted:
            self._broken = True
            self._close_display()
            self._plain()

    def note(self, message: str) -> None:
        """Until a percentage arrives, these are the only sign that the job is alive."""
        (ui.trace if self._pct is None else self.detail)(message)

    def error(self, message: str) -> None:
        self._errors += (ui.render(message).plain,)
        if not self._shared:
            ui.error(message)

    def done(
        self,
        *,
        size: int | None = None,
        next_command: str | None = None,
        confirmed: bool = True,
    ) -> None:
        result = Result(
            self._names[self._index],
            "done",
            self._monotonic() - self._started,
            size,
            next_command=next_command,
            confirmed=confirmed,
        )
        self._results += (result,)

    def _paint(self, stage: str) -> None:
        if self._write is not None:
            self._write(stage, self._pct or 0)
        elif self._live is None:
            self._live = Live(
                console=self._console,
                get_renderable=self._scene,
                redirect_stderr=self._shared,
                transient=True,
            )
            self._display.callback(self._live.stop)
            self._live.start(refresh=True)

    def _scene(self) -> RenderableType:
        """Rich calls this from its refresh thread, where an exception would be lost."""
        with contextlib.suppress(Exception):
            return self._ship_scene()
        self._broken = True
        return ""

    def _ship_scene(self) -> RenderableType:
        now = self._monotonic()
        pct = self._pct or 0
        width = min(self._console.width - _PCT_COLUMNS, _MAX_SCENE)
        bar = Table.grid(padding=(0, 2))
        bar.add_row(ProgressBar(total=100, completed=pct, width=width), f"{pct}%")
        elapsed = now - self._started
        facts = [
            self._stage or "starting",
            f"{ui.format_duration(elapsed)} elapsed",
        ]
        left = remaining(elapsed, pct)
        if left is not None:
            facts.append(f"about {ui.format_duration(left)} left")
        row = Text(sky(pct, width, int(now * 2)), style="cyan", no_wrap=True)
        status = Text("   ".join(facts), no_wrap=True, overflow="ellipsis")
        return Group(row, bar, status)

    def _plain(self) -> None:
        line = f"{self._stage}: {self._pct}%"
        if line != self._last_plain:
            self._last_plain = line
            with contextlib.suppress(Exception):
                print(line, flush=True)

    def _close_display(self) -> None:
        self._live = None
        with contextlib.suppress(Exception):
            self._display.close()

    def _set_title(self, status: str) -> None:
        title = f"{status} - ps5kit {self._command}"
        if self._animated and title != self._title:
            self._title = title
            with contextlib.suppress(Exception):
                self._console.set_window_title(title)

    def _stopped_title(self) -> None:
        at = "" if self._pct is None else f" at {self._pct}%"
        self._set_title(f"stopped{at}")

    def _succeed(self) -> None:
        if not self._interactive:
            return
        self._set_title("done")
        text = receipt(self._command, self._results, self._now())
        if not (self._long() and self._celebrated(text)):
            self._print(text)
        self._ring(1)

    def _fail(self, error: Ps5kitError) -> None:
        """A redirected stderr keeps every line it gets today, receipt or not."""
        self._stopped_title()
        rest = self._names[self._index + 1 :]
        on_receipt = self._interactive and self._drawn
        if not (on_receipt and self._shared):
            for message in self._errors if self._shared else ():
                ui.error(ui.safe(message))
            for name in rest:
                ui.warn(ui.safe(f"not attempted: {name}"))
        if not on_receipt:
            self._ring(3)
            return
        stopped = Result(
            self._names[self._index],
            "stopped",
            self._monotonic() - self._started,
            pct=self._pct,
            errors=self._errors or (str(error),),
        )
        skipped = (Result(name, "skipped") for name in rest)
        results = (*self._results, stopped, *skipped)
        printed = self._print(receipt(self._command, results, self._now()))
        error.shown = printed and self._shared
        self._ring(3)

    def _long(self) -> bool:
        return self._animated and self._monotonic() - self._began > _LONG_SECS

    def _celebrated(self, text: str) -> bool:
        with contextlib.suppress(Exception, KeyboardInterrupt):
            return self._celebrate(text)
        return False

    def _print(self, text: str) -> bool:
        """Stderr escapes what the terminal's encoding lacks, so it can always take over.

        A console that failed keeps the text queued and would fail on the bell too.
        """
        with contextlib.suppress(Exception):
            self._console.print(_colored(text), soft_wrap=True)
            return True
        self._console = Console()
        with contextlib.suppress(Exception):
            ui.trace(ui.safe(text))
            return True
        return False

    def _ring(self, times: int) -> None:
        """Terminals merge bells that arrive back to back."""
        if not self._long():
            return
        for count in range(times):
            if count:
                self._sleep(_BELL_GAP_SECS)
            with contextlib.suppress(Exception):
                self._console.bell()
