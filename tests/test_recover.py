import builtins
import re
from unittest.mock import Mock

import pytest

from ps5kit import config, recover


def run(dns: str = "", *, rebootstrap: bool = False, bootstrap: Mock | None = None):
    recover.recover(
        config.Config(host="10.0.0.2", dns=dns),
        rebootstrap=rebootstrap,
        bootstrap=bootstrap or Mock(),
        ping=lambda host: True,
        sleep=lambda seconds: None,
    )


def test_loops_until_ping(capsys: pytest.CaptureFixture[str]):
    ping = Mock(side_effect=[False, False, True])
    sleep = Mock()

    recover.recover(
        config.Config(host="10.0.0.2"),
        rebootstrap=False,
        bootstrap=Mock(),
        ping=ping,
        sleep=sleep,
    )

    assert ping.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(2,), (2,)]
    assert "waiting for ping (2)" in capsys.readouterr().err


def test_dns_configured(capsys: pytest.CaptureFixture[str]):
    run("[bold]kstuff.example")

    output = capsys.readouterr().err

    assert "[bold]kstuff.example" in output
    assert "network settings" in output.lower()


def test_dns_generic(capsys: pytest.CaptureFixture[str]):
    run()

    output = capsys.readouterr().err

    assert "elnino host" in output
    assert not re.search(r"\d{1,3}(\.\d{1,3}){3}", output)


def test_browser_instruction_and_no_stdin_read(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    read = Mock(side_effect=AssertionError("stdin read"))
    monkeypatch.setattr(builtins, "input", read)

    run()

    assert "User's Guide" in capsys.readouterr().err
    read.assert_not_called()


def test_rebootstrap_chains_once():
    events = Mock()
    events.ping.side_effect = [False, True]

    recover.recover(
        config.Config(host="10.0.0.2"),
        rebootstrap=True,
        bootstrap=events.bootstrap,
        ping=events.ping,
        sleep=lambda seconds: None,
    )
    skipped = Mock()
    run(bootstrap=skipped)

    assert [name for name, _, _ in events.mock_calls] == ["ping", "ping", "bootstrap"]
    assert skipped.call_count == 0
