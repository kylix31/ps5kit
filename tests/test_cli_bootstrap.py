from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from ps5kit import cli, config, elfldr

runner = CliRunner()


def test_bootstrap_flags_override_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config.set_value("ps5.host", "10.0.0.2")
    config.set_value("payloads.suite_elf", "/toml/suite.elf")
    config.set_value("payloads.kstuff_elf", "/toml/kstuff.elf")
    calls: list[tuple[config.Config, dict[str, Any]]] = []
    monkeypatch.setattr(
        elfldr, "bootstrap", lambda cfg, **kwargs: calls.append((cfg, kwargs))
    )
    suite = tmp_path / "suite.elf"
    kstuff = tmp_path / "kstuff.elf"

    result = runner.invoke(
        cli.app,
        ["bootstrap", "--suite", str(suite), "--kstuff", str(kstuff)]
        + ["--wait-elfldr-secs", "7"],
    )

    assert result.exit_code == 0
    [(cfg, kwargs)] = calls
    assert (cfg.suite_elf, cfg.kstuff_elf) == (suite, kstuff)
    assert kwargs["wait_elfldr_secs"] == 7
    assert config.load().suite_elf == Path("/toml/suite.elf")


def test_bootstrap_no_host_20():
    result = runner.invoke(cli.app, ["bootstrap"])
    assert result.exit_code == 20
    assert "ps5kit config set ps5.host" in result.output
