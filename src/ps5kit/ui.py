"""Terminal output.

Every human-readable sink parses Rich markup, on a TTY and on a pipe alike, so text from
the console or the filesystem must go through safe() first.
"""

import json
import os
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from rich.console import Console
from rich.errors import MarkupError
from rich.markup import escape
from rich.progress import Progress
from rich.table import Column, Table
from rich.text import Text

_ANSI = re.compile(r"\x1b\[[0-9;]*[mGK]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def strip(text: str) -> str:
    """For text bound for exception messages, where Rich escapes would show.

    File names that are not UTF-8 hold lone surrogates, which no terminal stream accepts.
    """
    clean = _CONTROL.sub("", _ANSI.sub("", text))
    return clean.encode("utf-8", "backslashreplace").decode("utf-8")


def safe(text: str) -> str:
    return escape(strip(text))


def render(markup: str) -> Text:
    """Unescaped text must neither drive the terminal nor crash on unbalanced tags."""
    markup = strip(markup)
    try:
        return Text.from_markup(markup, emoji=False)
    except MarkupError:
        return Text(markup)


def format_size(size: int) -> str:
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} GiB"
    return f"{size / 1024**2:.1f} MiB"


def format_duration(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    if not minutes:
        return f"{rest} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def interactive() -> bool:
    """Ignores FORCE_COLOR and the like, so output sent to a pipe or file stays plain."""
    capable = os.environ.get("TERM", "").lower() not in ("dumb", "unknown")
    return capable and sys.stdout.isatty()


def trace(msg: str) -> None:
    print(render(msg).plain, file=sys.stderr)


def _drop(msg: str) -> None:
    pass


def detail_sink(verbose: bool) -> Callable[[str], None]:
    """For technical lines: a file gets them all, a terminal only with `--verbose`.

    Ask before drawing: Rich 13.7 swaps stderr for a proxy that denies being a terminal.
    """
    return trace if verbose or not sys.stderr.isatty() else _drop


def out(msg: str) -> None:
    print(render(msg).plain)


def warn(msg: str) -> None:
    trace(msg)


def error(msg: str) -> None:
    trace(msg)


def emit_table(title: str, rows: Sequence[tuple[str, str]]) -> None:
    if not sys.stdout.isatty():
        for key, value in rows:
            print(f"{render(key).plain}: {render(value).plain}")
        return
    columns = (Column(overflow="fold"), Column(overflow="fold"))
    table = Table(*columns, title=render(title), show_header=False)
    for key, value in rows:
        table.add_row(render(key), render(value))
    Console().print(table)


def emit_json(obj: object) -> None:
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


@contextmanager
def progress() -> Iterator[Callable[[str, int], None]]:
    """A redirected stderr is left alone so warnings never leak into the bar's stdout."""
    if interactive():
        with Progress(redirect_stderr=sys.stderr.isatty()) as bar:
            task = bar.add_task("", total=100)

            def draw(label: str, pct: int) -> None:
                description = escape(render(label).plain)
                bar.update(task, description=description, completed=pct)

            yield draw
        return

    last: tuple[str, int] | None = None

    def write(label: str, pct: int) -> None:
        nonlocal last
        if (label, pct) != last:
            last = (label, pct)
            print(f"{render(label).plain}: {pct}%", flush=True)

    yield write
