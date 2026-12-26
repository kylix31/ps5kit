import subprocess
from typing import Any
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from ps5kit import ExitCode, Ps5kitError, cli, config, elfldr

runner = CliRunner()


def test_recover_exit_codes(monkeypatch: pytest.MonkeyPatch):
    ping = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", ping)
    bootstraps: list[config.Config] = []

    def panic(cfg: config.Config, **kwargs: Any) -> None:
        bootstraps.append(cfg)
        raise Ps5kitError("post-kstuff drop", ExitCode.PANIC)

    monkeypatch.setattr(elfldr, "bootstrap", panic)

    assert runner.invoke(cli.app, ["recover"]).exit_code == 20

    config.set_value("ps5.host", "10.0.0.2")
    assert runner.invoke(cli.app, ["recover"]).exit_code == 0
    assert bootstraps == []
    assert runner.invoke(cli.app, ["recover", "--rebootstrap"]).exit_code == 15
    assert [cfg.host for cfg in bootstraps] == ["10.0.0.2"]

    ping.side_effect = KeyboardInterrupt
    assert runner.invoke(cli.app, ["recover"]).exit_code == 130
