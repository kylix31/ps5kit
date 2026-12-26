import re
from pathlib import Path

import pytest
import typer

from ps5kit import ExitCode, cli, config

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
MANUAL = (ROOT / "docs" / "commands.md").read_text(encoding="utf-8")
COMMANDS = (
    "status",
    "bootstrap",
    "inspect",
    "install",
    "launch",
    "convert",
    "serve",
    "recover",
    "shell",
    "cache clear",
    "config set",
    "config get",
)


def registered_commands() -> set[str]:
    names: set[str] = set()
    for name, command in typer.main.get_command(cli.app).commands.items():
        subcommands = getattr(command, "commands", {})
        names |= {f"{name} {sub}" for sub in subcommands} or {name}
    return names


def test_readme_sells_before_it_explains() -> None:
    order = [
        "docs/assets/logo-light.svg",
        "Your PS5 takes deliveries now.",
        "docs/assets/demo.svg",
        "pipx install git+https://github.com/kylix31/ps5kit",
    ]
    assert sorted(order, key=README.index) == order
    assert re.findall(r"^## (.+)$", README, re.MULTILINE) == [
        "Get on board",
        "Before you launch",
        "First flight",
        "What is in the hold",
        "Autopilot",
        "Reporting problems",
        "Fine print",
    ]


def test_readme_shows_how_to_save_the_skill() -> None:
    autopilot = README.split("## Autopilot", 1)[1].split("\n## ", 1)[0]
    assert (
        "mkdir -p ~/.agents/skills/ps5kit\n"
        "ps5kit --skill > ~/.agents/skills/ps5kit/SKILL.md\n"
    ) in autopilot
    assert "~/.claude/skills/ps5kit" in autopilot


def test_manual_explains_what_agents_and_scripts_see() -> None:
    for text in ("ps5kit --skill", "`next: `", "`install` row", "closes the game"):
        assert text in MANUAL


def test_readme_warns_about_the_kernel_panic_where_it_can_happen() -> None:
    flight = README.split("## First flight", 1)[1].split("\n## ", 1)[0]
    assert "> [!WARNING]" in flight
    assert "kernel panic" in flight


def test_readme_links_the_real_sources() -> None:
    for repo in (
        "manos555555/PS5-Suite",
        "Fenix46/kstuff-ng-14.xx",
        "quer3q/ps5-dump-forge",
    ):
        assert f"https://github.com/{repo}" in README
    for page in (README, MANUAL):
        assert "sleirsgoevy" not in page
        assert "kstuff-build" not in page


def test_images_have_alt_text() -> None:
    images = re.findall(r"<img[^>]*>", README)
    assert len(images) == 2
    assert all(re.search(r'alt="[^"]{20,}"', image) for image in images)


@pytest.mark.parametrize("page", ["README.md", "docs/commands.md"])
def test_relative_links_point_to_files(page: str) -> None:
    text = (ROOT / page).read_text(encoding="utf-8")
    links = re.findall(r'\]\(([^)#]+)|(?:src|srcset)="([^"]+)"', text)
    targets = [first or second for first, second in links]
    local = [target for target in targets if not target.startswith("https://")]
    folder = (ROOT / page).parent
    assert [target for target in local if not (folder / target).is_file()] == []


def test_manual_scripting_table_matches_exit_codes() -> None:
    section = re.search(
        r"^## Scripting\n(.*?)(?=^## |\Z)", MANUAL, re.MULTILINE | re.DOTALL
    )
    assert section is not None
    codes = re.findall(r"^\| *(\d+) *\|", section[1], re.MULTILINE)
    assert {int(code) for code in codes} == {int(c) for c in ExitCode}
    assert "Usage errors exit 2" in section[1]


def test_manual_documents_rebuild_path() -> None:
    assert "ps5kit convert FOLDER -o OUT.pkg && ps5kit install OUT.pkg" in MANUAL


def test_manual_mentions_every_command() -> None:
    assert [name for name in COMMANDS if f"ps5kit {name}" not in MANUAL] == []
    assert set(COMMANDS) <= registered_commands()


def test_manual_offers_verbose_where_the_command_does() -> None:
    commands = typer.main.get_command(cli.app).commands
    offered = {
        name
        for name, command in commands.items()
        if any("--verbose" in param.opts for param in command.params)
    }
    synopses = re.findall(r"^`ps5kit (\w+)[^`]*\[--verbose\]`$", MANUAL, re.MULTILINE)
    assert sorted(synopses) == sorted(offered)
    assert "ps5kit install MyGame.pkg --verbose" in MANUAL
    assert "ps5kit install MyGame.pkg 2> install.log" in MANUAL


def test_manual_documents_the_animation_switch() -> None:
    assert "ps5kit config set ui.animations false" in MANUAL
    assert "NO_COLOR" in MANUAL


def test_manual_lists_every_config_key() -> None:
    listed = MANUAL.split("The keys are ", 1)[1].split("\n\n", 1)[0]
    assert set(re.findall(r"`([a-z_0-9.]+)`", listed)) == set(config.KEYS)
