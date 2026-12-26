"""A checklist for commands that wait on the console: one line per event that happened."""

import contextlib
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

from rich.console import Console
from rich.live import Live
from rich.text import Text

from ps5kit import Ps5kitError, signals, ui

Step = Callable[[str], AbstractContextManager[object]]

_STYLES = {"..": "yellow", "ok": "green", "XX": "bold red"}


class Steps:
    """Drawing is best effort: without a live line the notes show and the work goes on."""

    def __init__(
        self,
        *,
        animations: bool,
        verbose: bool = False,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._monotonic = monotonic
        self._began = monotonic()
        self._console = Console()
        self._animated = animations and ui.interactive()
        self._shared = self._animated and sys.stderr.isatty()
        self._detail = ui.detail_sink(verbose)
        self._broken = False
        self._signals = contextlib.ExitStack()
        self._live: Live | None = None

    def __enter__(self) -> Self:
        self._began = self._monotonic()
        if self._animated:
            self._signals.enter_context(signals.hangup_as_interrupt())
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._signals.close()

    @contextlib.contextmanager
    def step(self, label: str) -> Iterator[None]:
        if not self._animated:
            yield
            return
        self._show(label)
        mark = ""
        try:
            yield
            mark = "ok"
        except Ps5kitError:
            mark = "XX"
            raise
        finally:
            self._settle(mark, label)

    def note(self, message: str) -> None:
        """Without a checklist on screen, the notes are all there is to follow."""
        listed = self._animated and not self._broken
        (self._detail if listed else ui.trace)(message)

    def _line(self, mark: str, label: str) -> Text:
        minutes, seconds = divmod(int(self._monotonic() - self._began), 60)
        rest = f"  {label:<24}  {minutes:02}:{seconds:02}"
        return Text.assemble(" ", (mark, _STYLES[mark]), rest, no_wrap=True)

    def _show(self, label: str) -> None:
        with contextlib.suppress(Exception):
            live = Live(
                console=self._console,
                get_renderable=lambda: self._line("..", label),
                redirect_stderr=self._shared,
                transient=True,
            )
            live.start(refresh=True)
            self._live = live
        self._broken = self._live is None

    def _settle(self, mark: str, label: str) -> None:
        live, self._live = self._live, None
        if live is not None:
            with contextlib.suppress(Exception):
                live.stop()
        if mark:
            with contextlib.suppress(Exception):
                self._console.print(self._line(mark, label))
