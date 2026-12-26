import tomllib
from pathlib import Path

from ps5kit import install

PYPROJECT = tomllib.loads(
    (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
)


def test_project_urls_are_declared() -> None:
    urls = PYPROJECT["project"].get("urls", {})
    repository = "https://github.com/kylix31/ps5kit"
    assert urls == {
        "Homepage": repository,
        "Issues": f"{repository}/issues",
        "Changelog": f"{repository}/blob/main/CHANGELOG.md",
    }
    assert urls["Issues"] == install.ISSUES_URL


def test_sdist_ships_only_the_include_list() -> None:
    targets = PYPROJECT.get("tool", {}).get("hatch", {}).get("build", {})
    assert targets.get("targets", {}).get("sdist", {}).get("include") == [
        "/src/ps5kit/**/*.py",
        "/src/ps5kit/SKILL.md",
        "/tests/**/*.py",
        "/tests/fixtures/*",
        "/scripts/demo/*",
        "/docs/commands.md",
        "/docs/assets/*.svg",
        "/README.md",
        "/CHANGELOG.md",
        "/LICENSE",
    ]
