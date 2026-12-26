"""The skill is a copy of facts that live in the code, so each copy is compared."""

import ast
import re
import shlex
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_docs import COMMANDS
from test_help import label_lines, resolve
from typer.testing import CliRunner

import ps5kit
from ps5kit import ExitCode, cli, config

runner = CliRunner()

SOURCE = Path(ps5kit.__file__).parent
SKILL = SOURCE / "SKILL.md"
PLACEHOLDERS = {"ps5kit --skill", "ps5kit COMMAND --help"}


@pytest.fixture(scope="module")
def skill() -> str:
    return SKILL.read_text(encoding="ascii")


def section(text: str, title: str) -> str:
    return text.split(f"\n## {title}\n", 1)[1].split("\n## ", 1)[0]


def quoted(text: str) -> list[str]:
    """Inline code spans and the lines of fenced blocks."""
    fences = re.findall(r"^```\w*\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)
    prose = re.sub(r"^```\w*\n.*?^```$", "", text, flags=re.MULTILINE | re.DOTALL)
    spans = re.findall(r"`([^`\n]+)`", prose)
    return [*spans, *(line for fence in fences for line in fence.splitlines())]


def command_lines(text: str) -> Iterator[list[str]]:
    """Everything quoted that starts like a command, without the program name."""
    first_words = {name.split()[0] for name in COMMANDS}
    for line in quoted(text):
        if line in PLACEHOLDERS:
            continue
        words = shlex.split(line)
        if words[0] == "ps5kit":
            yield words[1:]
        elif words[0] in first_words:
            yield words


def unknown(text: str) -> list[str]:
    """Quoted commands and options that the real parser does not have."""
    wrong = []
    for words in command_lines(text):
        try:
            command, rest = resolve(words)
        except (KeyError, IndexError):
            wrong.append(" ".join(words))
            continue
        options = {name for param in command.params for name in param.opts}
        wrong += [word for word in rest if word[0] == "-" and word not in options]
    known = {
        name
        for command in COMMANDS
        for param in resolve(command.split())[0].params
        for name in param.opts
    }
    alone = [line.split()[0] for line in quoted(text) if line.startswith("--")]
    return wrong + [option for option in alone if option not in known]


@pytest.mark.parametrize("columns", ["40", "200"])
def test_skill_is_printed_byte_for_byte_even_with_a_broken_config(
    columns: str,
) -> None:
    config.config_path().parent.mkdir(parents=True, exist_ok=True)
    config.config_path().write_text("[ps5\n")
    result = runner.invoke(cli.app, ["--skill"], env={"COLUMNS": columns})
    assert (result.exit_code, result.stderr) == (0, "")
    assert result.stdout_bytes == SKILL.read_bytes()


def test_running_alone_still_prints_the_help() -> None:
    """The root callback must not change what a bare `ps5kit` does."""
    alone = runner.invoke(cli.app, [])
    shown = runner.invoke(cli.app, ["--help"]).stdout
    assert (alone.exit_code, alone.stdout.strip()) == (2, shown.strip())
    assert "--skill" in shown


def test_skill_format(skill: str) -> None:
    _, frontmatter, body = skill.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in frontmatter.splitlines())
    assert set(fields) == {"name", "description"}
    assert fields["name"] == "ps5kit"
    assert fields["description"].startswith("Use when")
    assert len(fields["description"]) <= 1024
    assert ": " not in fields["description"], "YAML would read a second key"
    assert body.startswith("\n# ps5kit\n")
    assert len(skill.splitlines()) <= 150


def test_skill_exit_codes_are_the_real_ones(skill: str) -> None:
    rows = re.findall(
        r"^\| (\d+) ?(\w*) \|", section(skill, "Exit codes"), re.MULTILINE
    )
    named = {(str(code.value), code.name) for code in ExitCode}
    assert len(rows) == len(ExitCode) + 1
    assert set(rows) == {("2", ""), *named}


def test_panic_row_leaves_the_next_step_to_status(skill: str) -> None:
    """With port 9021 open the way out is bootstrap, not a second elnino."""
    [row] = re.findall(r"^\| 15 PANIC .*$", section(skill, "Exit codes"), re.MULTILINE)
    assert "follow its `next:` line" in row
    assert "elnino" not in row


def test_skill_asks_first_for_what_the_help_asks_first(skill: str) -> None:
    rows = re.findall(r"^\| (`.*?) \|", section(skill, "Ask first"), re.MULTILINE)
    in_skill = {command for row in rows for command in re.findall(r"`([^`]+)`", row)}
    in_help = set()
    for name in COMMANDS:
        for line in label_lines(name, "Ask first"):
            option = re.search(r" for (--[\w-]+)\.$", line)
            in_help.add(f"{name} {option[1]}" if option else name)
    assert in_skill == in_help
    assert len(in_skill) == 6


def test_skill_names_only_real_commands_and_options(skill: str) -> None:
    assert unknown(skill) == []


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("`ps5kit instal X`", ["instal X"]),
        ("`status --jason`", ["--jason"]),
        ("use `--hots` here", ["--hots"]),
        ("```sh\nps5kit cache wipe\n```", ["cache wipe"]),
        ("`ps5kit launch PPSA00000`, `--host`, `idle`", []),
    ],
)
def test_the_check_for_unknown_commands_finds_them(text: str, wrong: list[str]) -> None:
    assert unknown(text) == wrong


def test_skill_mentions_every_command(skill: str) -> None:
    mentioned = [" ".join(words) for words in command_lines(skill)]
    missing = [
        name
        for name in COMMANDS
        if not any(line == name or line.startswith(f"{name} ") for line in mentioned)
    ]
    assert missing == []


def suggests_firmware_update(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.;:!?])\s+|\n\s*\n|\|", text)
    newer = re.compile(r"\b(updat\w*|upgrad\w*|newer version)\b", re.IGNORECASE)
    machine = re.compile(r"\b(firmware|console|PS5)\b", re.IGNORECASE)
    return [s for s in sentences if newer.search(s) and machine.search(s)]


def test_no_text_suggests_a_firmware_update(skill: str) -> None:
    """It would remove the jailbreak, and nobody can undo it."""
    literals = [
        node.value
        for path in SOURCE.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    assert [
        s for text in [skill, *literals] for s in suggests_firmware_update(text)
    ] == []
    assert suggests_firmware_update("Fails? Update the console firmware.") != []


def test_skill_warns_against_newer_firmware(skill: str) -> None:
    """Without this, agents answered a PKG for newer firmware with a console update."""
    warning = " ".join(section(skill, "Ask first").split())
    assert "Never tell the user to move the console to newer firmware." in warning
    assert "removes the jailbreak" in warning


def test_sdist_includes_the_skill() -> None:
    project = tomllib.loads((SOURCE.parents[1] / "pyproject.toml").read_text())
    include = project["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    assert "/src/ps5kit/SKILL.md" in include
