import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ps5kit import cli, config

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def forge_on_path(
    tmp_path: Path,
    fake_forge: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., None]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))

    def install(exit_code: int = 0, **changes: Any) -> None:
        data = json.loads((FIXTURES / "inspect_clean.json").read_text())
        script = fake_forge(stdout=json.dumps(data | changes), exit_code=exit_code)
        shutil.move(script, bin_dir / "ps5-dump-forge")

    return install


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    path = tmp_path / "game.pkg"
    path.write_bytes(b"pkg")
    return path


def _inspect(*args: str) -> Any:
    return CliRunner().invoke(cli.app, ["inspect", *args])


@pytest.mark.parametrize(
    ("changes", "flags", "code"),
    [
        ({}, [], 0),
        ({"findings": ["x"]}, [], 10),
        ({"firmware": "15.00"}, [], 0),
        ({"firmware": "15.00"}, ["--strict-fw"], 10),
        ({"exit_code": 1}, [], 30),
    ],
)
def test_inspect_exit_codes(
    forge_on_path: Callable[..., None],
    pkg: Path,
    changes: dict[str, Any],
    flags: list[str],
    code: int,
) -> None:
    forge_on_path(**changes)
    assert _inspect(str(pkg), *flags).exit_code == code


def test_inspect_unreadable_pkg_exit_22(
    forge_on_path: Callable[..., None], tmp_path: Path
) -> None:
    forge_on_path()
    assert _inspect(str(tmp_path / "missing.pkg")).exit_code == 22


def test_inspect_json_has_gate_and_omits_blobs(
    forge_on_path: Callable[..., None], pkg: Path
) -> None:
    forge_on_path(findings=["x"])
    result = _inspect(str(pkg), "--json")
    assert result.exit_code == 10
    report = json.loads(result.stdout)
    assert report["blockers"] == ["findings: x"]
    assert report["warnings"] == []
    assert not {"cover", "param_json", "next_step"} & report.keys()
    assert "next: use another PKG" in result.stderr
    assert report["kind"] == "pkg"
    assert report["ps4_kind"] is False


def test_inspect_uses_configured_firmware(
    forge_on_path: Callable[..., None], pkg: Path
) -> None:
    forge_on_path(firmware="13.60")
    config.set_value("ps5.firmware", "13.00")
    result = _inspect(str(pkg), "--strict-fw")
    assert result.exit_code == 10
    assert "13.60 > console 13.00" in result.stderr


def test_inspect_empty_firmware_skips_the_check(
    forge_on_path: Callable[..., None], pkg: Path
) -> None:
    forge_on_path(firmware="99.00")
    config.set_value("ps5.firmware", "")
    result = _inspect(str(pkg), "--strict-fw")
    assert result.exit_code == 0
    assert "Warnings: none." in result.stdout


def test_inspect_uses_configured_dump_forge(
    forge_on_path: Callable[..., None], pkg: Path, tmp_path: Path
) -> None:
    forge_on_path()
    missing = str(tmp_path / "does-not-exist")
    config.set_value("tools.dump_forge", missing)
    result = _inspect(str(pkg))
    assert result.exit_code == 30
    assert missing in result.stderr


def test_inspect_text_strips_control_bytes_and_keeps_brackets(
    forge_on_path: Callable[..., None], pkg: Path
) -> None:
    forge_on_path(title_name="\x1b]0;evil\x07[red]Game")
    result = _inspect(str(pkg))
    assert result.exit_code == 0
    assert "[red]Game" in result.stdout
    assert "\x1b" not in result.stdout


def test_inspect_does_not_require_ps5_host(
    forge_on_path: Callable[..., None], pkg: Path
) -> None:
    forge_on_path()
    result = _inspect(str(pkg))
    assert result.exit_code == 0
    assert "UP0000-PPSA00000_00-PS5KITFIXTURE000" in result.stdout
