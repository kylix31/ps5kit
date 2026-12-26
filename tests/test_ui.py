import io
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from rich.console import Console

from ps5kit import ui


def test_emit_table_plain_when_piped(capsys: pytest.CaptureFixture[str]) -> None:
    ui.emit_table("Status", [("ping", "ok"), ("info", ui.safe("[prefix]foo"))])

    out = capsys.readouterr().out
    assert out == "ping: ok\ninfo: [prefix]foo\n"
    assert not any("\u2500" <= char <= "\u257f" for char in out)


def test_emit_table_draws_and_keeps_literal_brackets_on_tty(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    ui.emit_table("Status", [("info", ui.safe("[prefix]foo"))])

    out = capsys.readouterr().out
    assert "Status" in out
    assert "[prefix]foo" in out
    assert any("\u2500" <= char <= "\u257f" for char in out)


def test_safe_strips_ansi_and_markup() -> None:
    console = Console(force_terminal=False)

    with console.capture() as capture:
        console.print(ui.safe("\x1b[31m[red]x"))

    assert capture.get() == "[red]x\n"


def test_safe_strips_control_characters_but_keeps_whitespace() -> None:
    assert ui.safe("a\x00\x07\x0b\x1b\x1f\x7fb\t\r\n") == "ab\t\r\n"


@pytest.mark.parametrize("emit", [ui.trace, ui.warn, ui.error])
def test_messages_go_to_stderr_as_literal_text(
    emit: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    emit(ui.safe("[red]x :smile: " + "y" * 100))

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "[red]x :smile: " + "y" * 100 + "\n"


@pytest.mark.parametrize(
    ("on_terminal", "verbose", "shown"),
    [(True, False, False), (True, True, True), (False, False, True)],
)
def test_detail_lines_need_verbose_only_on_a_terminal(
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    on_terminal: bool,
    verbose: bool,
    shown: bool,
) -> None:
    fake_tty(stderr=on_terminal)

    ui.detail_sink(verbose)("GET /api -> 200")

    assert capsys.readouterr().err == ("GET /api -> 200\n" if shown else "")


def test_detail_choice_survives_a_replaced_stderr(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rich 13.7 swaps stderr for a proxy that denies being a terminal."""
    fake_tty(stderr=True)
    detail = ui.detail_sink(False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)

    detail("GET /api -> 200")

    assert capsys.readouterr().err == ""


def test_unbalanced_markup_is_printed_instead_of_raising(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ui.error("ls: [/data] not found")

    assert capsys.readouterr().err == "ls: [/data] not found\n"


def test_progress_non_tty_plain_lines(capsys: pytest.CaptureFixture[str]) -> None:
    with ui.progress() as update:
        update("transferring", 42)
        update("transferring", 42)
        update("transferring", 43)

    out = capsys.readouterr().out
    assert out == "transferring: 42%\ntransferring: 43%\n"
    assert "\x1b" not in out


def test_progress_tty_draws_bar_with_literal_label(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    with ui.progress() as update:
        update(ui.safe("[prefix]copy"), 42)

    out = capsys.readouterr().out
    assert "[prefix]copy" in out
    assert "42%" in out


def test_progress_tty_keeps_warnings_on_redirected_stderr(
    fake_tty: Callable[..., None], capsys: pytest.CaptureFixture[str]
) -> None:
    fake_tty()

    with ui.progress() as update:
        update("transferring", 1)
        ui.warn("slow link")

    captured = capsys.readouterr()
    assert captured.err == "slow link\n"
    assert "slow link" not in captured.out


def test_emit_json_stdout_parseable_after_trace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ui.trace("GET /api -> 200")
    ui.emit_json({"title": "Ratch\u00e9t", "path": Path("/data/pkg")})

    out = capsys.readouterr().out
    assert json.loads(out) == {"title": "Ratch\u00e9t", "path": "/data/pkg"}
    assert "Ratch\u00e9t" in out
    assert out.endswith("}\n")


def test_warn_strips_ansi_when_piped(capsys: pytest.CaptureFixture[str]) -> None:
    ui.warn("\x1b[31mboom\x1b[0m")

    err = capsys.readouterr().err
    assert "boom" in err
    assert "\x1b" not in err


def test_emit_table_strips_osc_when_piped(capsys: pytest.CaptureFixture[str]) -> None:
    ui.emit_table("Status", [("\x1b]0;attack\x07", "\x1b]0;attack\x07")])

    out = capsys.readouterr().out
    assert "attack" in out
    assert "\x1b" not in out
    assert "\x07" not in out


def test_emit_table_tty_long_value_does_not_truncate(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 62-char URL cannot fit in 40 columns, so folded cells are rejoined."""
    url = "http://192.168.0.10:18995/" + "A" * 36
    console = Console(force_terminal=True, width=40, record=True, file=io.StringIO())
    fake_tty()
    monkeypatch.setattr(ui, "Console", lambda: console)

    ui.emit_table("Status", [("url", url)])

    cells = [line.split("\u2502") for line in console.export_text().splitlines()]
    assert url in "".join(row[2].strip() for row in cells if len(row) == 4)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0 s"), (59.9, "59 s"), (60, "1 min"), (1980, "33 min"), (4320, "1 h 12 min")],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert ui.format_duration(seconds) == text


@pytest.mark.parametrize(
    ("size", "text"), [(1024**2, "1.0 MiB"), (184 * 1024**3, "184.0 GiB")]
)
def test_format_size(size: int, text: str) -> None:
    assert ui.format_size(size) == text


@pytest.mark.parametrize(
    ("term", "expected"), [("xterm", True), ("dumb", False), ("unknown", False)]
)
def test_interactive_needs_a_capable_terminal(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    term: str,
    expected: bool,
) -> None:
    fake_tty()
    monkeypatch.setenv("TERM", term)
    assert ui.interactive() is expected


def test_interactive_is_false_when_piped() -> None:
    assert ui.interactive() is False


def test_progress_on_a_dumb_terminal_prints_plain_lines(
    fake_tty: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_tty()
    monkeypatch.setenv("TERM", "dumb")

    with ui.progress() as update:
        update("transferring", 42)

    assert capsys.readouterr().out == "transferring: 42%\n"


def test_text_reaching_the_terminal_has_no_c1_controls_or_lone_surrogates() -> None:
    assert ui.strip("a\x9b2Jb\x9dc\x85d") == "a2Jbcd"
    assert ui.render("Edi\udce7\udce3o.pkg").plain == "Edi\\udce7\\udce3o.pkg"
    assert ui.render("caf\u00e9 \U0001f680").plain == "caf\u00e9 \U0001f680"
