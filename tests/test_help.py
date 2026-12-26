"""What each help page promises, read from the page and from the real parser."""

import shlex
from collections.abc import Sequence

import pytest
import typer
from rich.text import Text
from test_docs import COMMANDS
from typer.testing import CliRunner

from ps5kit import EXIT_MEANINGS, ExitCode, cli
from ps5kit.cli.helptext import command_help

runner = CliRunner()

LABELS = ("Console", "Takes", "Needs", "Ask first", "Example")


def rendered(*command: str, app: typer.Typer = cli.app) -> str:
    """One line, because the terminal width decides where the text wraps."""
    result = runner.invoke(app, [*command, "--help"], env={"COLUMNS": "80"})
    assert result.exit_code == 0
    return " ".join(result.stdout.split())


def resolve(words: Sequence[str]):
    """The registered command that `words` name, and the words left for it."""
    command, rest = typer.main.get_command(cli.app), list(words)
    while hasattr(command, "commands"):
        command = command.commands[rest.pop(0)]
    return command, rest


def label_lines(name: str, label: str) -> list[str]:
    command, _ = resolve(name.split())
    lines = Text.from_markup(command.help).plain.splitlines()
    prefix = f"{label}: "
    return [line.removeprefix(prefix) for line in lines if line.startswith(prefix)]


def parse(command_line: str) -> None:
    """Runs the parser alone, so nothing reaches a console."""
    program, *words = shlex.split(command_line)
    assert program == "ps5kit"
    command, rest = resolve(words)
    command.make_context(command.name, rest)


@pytest.mark.parametrize("name", COMMANDS)
def test_help_labels_survive_rendering_in_order(name: str) -> None:
    text = rendered(*name.split())
    present = [label for label in LABELS if f"{label}: " in text]
    assert {"Console", "Takes", "Example"} <= set(present)
    assert present == sorted(present, key=lambda label: text.index(f"{label}: "))
    for label in present:
        for line in label_lines(name, label):
            assert f"{label}: {line}" in text


@pytest.mark.parametrize("name", COMMANDS)
def test_every_label_starts_its_own_line(name: str) -> None:
    page = runner.invoke(cli.app, [*name.split(), "--help"], env={"COLUMNS": "80"})
    starts = [line.strip() for line in page.stdout.splitlines()]
    for label in ("Console", "Takes", "Example"):
        assert any(line.startswith(f"{label}: ") for line in starts)


@pytest.mark.parametrize("name", COMMANDS)
def test_examples_parse_with_the_real_parser(name: str) -> None:
    examples = label_lines(name, "Example")
    assert examples
    for example in examples:
        assert example.startswith(f"ps5kit {name}")
        parse(example)


def test_commands_that_need_a_yes() -> None:
    lines = {name: label_lines(name, "Ask first") for name in COMMANDS}
    assert {name: line for name, [*line] in lines.items() if line} == {
        "bootstrap": ["AI agents need the user's yes."],
        "launch": ["AI agents need the user's yes."],
        "shell": ["AI agents need the user's yes."],
        "install": ["AI agents need the user's yes for --force."],
        "recover": ["AI agents need the user's yes for --rebootstrap."],
        "cache clear": ["AI agents need the user's yes for --payloads."],
    }


def test_inspect_explains_the_gate() -> None:
    text = rendered("inspect")
    for word in ("emulator files", "findings", "--strict-fw", "ps5kit convert"):
        assert word in text


def test_status_explains_an_unknown_install() -> None:
    """Agents read `"install": null` as proof that no install was running."""
    assert (
        "While the Suite is down, install is null (- in the table). That means "
        "unknown: an install can still be running."
    ) in rendered("status")


def test_root_help_shows_the_order_the_codes_and_the_skill() -> None:
    text = rendered()
    assert "AI agents: run ps5kit --skill first." in text
    assert "status, bootstrap, inspect, install, launch" in text
    assert "ps5.host" in text
    for code in ExitCode:
        assert f"{code.value} {code.name}: {EXIT_MEANINGS[code]}" in text
        assert len(EXIT_MEANINGS[code].split()) <= 8


def test_command_list_shows_only_the_summary() -> None:
    text = rendered()
    assert "Probe the console and print its state." in text
    assert "Console: " not in text


def test_square_brackets_survive_the_markup() -> None:
    app = typer.Typer()
    text = command_help(
        "Do [one] thing.",
        console="[bold]not[/bold] used",
        takes="[1-2] minutes",
        needs="[a] file",
        ask_first="[yes]",
        details="More [red]text.",
        examples=["ps5kit x [PKG...]"],
    )
    app.command("x", help=text)(lambda: None)
    app.command("y")(lambda: None)
    page = rendered("x", app=app)
    for kept in (
        "Do [one] thing. More [red]text. Console: [bold]not[/bold] used",
        "Takes: [1-2] minutes Needs: [a] file Ask first: [yes]",
        "Example: ps5kit x [PKG...]",
    ):
        assert kept in page
