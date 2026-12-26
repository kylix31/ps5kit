"""The mode of the config file and an empty payload path."""

from __future__ import annotations

from pathlib import Path

import pytest

from ps5kit import ExitCode, Ps5kitError
from ps5kit import config as cfg


def test_set_value_preserves_file_mode(tmp_path: Path) -> None:
    target = tmp_path / "config.toml"
    target.write_text('[ps5]\nhost = "10.0.0.1"\n')
    target.chmod(0o600)
    cfg.set_value("ps5.host", "10.0.0.2", target)
    assert target.stat().st_mode & 0o7777 == 0o600


def test_empty_elf_path_rejected(tmp_path: Path) -> None:
    target = tmp_path / "config.toml"
    target.write_text('[payloads]\nsuite_elf = ""\n')
    with pytest.raises(Ps5kitError) as exc:
        cfg.load(target)
    assert exc.value.code is ExitCode.CONFIG
