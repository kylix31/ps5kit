import json
from collections.abc import Callable
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from ps5kit import ExitCode, Ps5kitError, cli, config

runner = CliRunner()


def raising(error: BaseException) -> Callable[[], None]:
    def command() -> None:
        raise error

    return cli.guard(command)


def exit_status(error: BaseException) -> int:
    with pytest.raises(SystemExit) as excinfo:
        raising(error)()
    return excinfo.value.code


def test_help_lists_every_exit_code():
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    for code in ExitCode:
        assert f"{code.value} {code.name}" in result.output


def test_guard_maps_error_code(capsys: pytest.CaptureFixture[str]):
    assert exit_status(Ps5kitError("x", ExitCode.PORT_IN_USE)) == 14
    assert capsys.readouterr().err == "x\n"


def test_guard_maps_keyboard_interrupt_130(capsys: pytest.CaptureFixture[str]):
    assert exit_status(KeyboardInterrupt()) == 130
    assert capsys.readouterr().err == ""


def test_guard_unexpected_exception_exit_1(capsys: pytest.CaptureFixture[str]):
    assert exit_status(ValueError("boom")) == 1
    assert "Traceback" in capsys.readouterr().err


def test_guard_passes_typer_exit_through():
    with pytest.raises(typer.Exit):
        raising(typer.Exit(3))()


def test_load_config_save_persists_host():
    cfg = cli.load_config("10.0.0.9", True, None, None)
    assert cfg.host == "10.0.0.9"
    assert config.load().host == "10.0.0.9"
    with pytest.raises(Ps5kitError) as excinfo:
        cli.load_config(None, True, None, None)
    assert excinfo.value.code == 20


def test_load_config_overrides_without_save(tmp_path: Path):
    cfg = cli.load_config("h", False, "1.2.3.4", 2, suite=tmp_path, kstuff=tmp_path)
    assert (cfg.host, cfg.host_ip, cfg.port) == ("h", "1.2.3.4", 2)
    assert (cfg.suite_elf, cfg.kstuff_elf) == (tmp_path, tmp_path)
    assert not config.config_path().exists()


def test_config_set_get_roundtrip():
    assert (
        runner.invoke(cli.app, ["config", "set", "server.port", "19000"]).exit_code == 0
    )
    result = runner.invoke(cli.app, ["config", "get", "server.port"])
    assert result.exit_code == 0
    assert result.stdout == "19000\n"


def test_config_get_prints_a_value_config_set_accepts():
    result = runner.invoke(cli.app, ["config", "get", "ui.animations"])
    assert result.stdout == "true\n"
    listing = runner.invoke(cli.app, ["config", "get"]).stdout
    assert "ui.animations = true\n" in listing


def test_config_get_json():
    result = runner.invoke(cli.app, ["config", "get", "--json"])
    assert result.exit_code == 0
    assert set(json.loads(result.stdout)) == {
        "ps5",
        "payloads",
        "server",
        "recover",
        "tools",
        "ui",
    }


@pytest.mark.parametrize(
    "args",
    [["config", "set", "ps5.bogus", "x"], ["config", "get", "ps5.bogus"]],
)
def test_config_unknown_key_20(args: list[str]):
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 20
    assert "unknown config key: ps5.bogus" in result.stderr


def make_cache() -> tuple[Path, Path]:
    crc = config.cache_dir() / "crc"
    payloads = config.cache_dir() / "payloads"
    for directory in (crc, payloads):
        directory.mkdir(parents=True)
        (directory / "file").write_text("x")
    return crc, payloads


def test_cache_clear_keeps_payloads():
    crc, payloads = make_cache()
    assert runner.invoke(cli.app, ["cache", "clear"]).exit_code == 0
    assert not crc.exists()
    assert (payloads / "file").exists()


def test_cache_clear_payloads():
    crc, payloads = make_cache()
    assert runner.invoke(cli.app, ["cache", "clear", "--payloads"]).exit_code == 0
    assert not crc.exists()
    assert not payloads.exists()


def test_cache_clear_when_absent_exit_0():
    assert runner.invoke(cli.app, ["cache", "clear", "--payloads"]).exit_code == 0


def test_guard_does_not_repeat_a_shown_error(capsys: pytest.CaptureFixture[str]):
    @cli.guard
    def fail() -> None:
        error = Ps5kitError("already on the receipt", ExitCode.INSTALL_ERROR)
        error.shown = True
        raise error

    with pytest.raises(SystemExit) as excinfo:
        fail()

    assert excinfo.value.code == ExitCode.INSTALL_ERROR
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
