import os
import subprocess
from pathlib import Path

import httpx
import pytest

from ps5kit import ExitCode, Ps5kitError


def test_exit_code_table_matches_doc():
    assert {int(c) for c in ExitCode} == {
        0,
        1,
        10,
        11,
        12,
        13,
        14,
        15,
        20,
        21,
        22,
        30,
        130,
    }


def test_error_code_defaults_to_generic():
    with pytest.raises(Ps5kitError) as excinfo:
        raise Ps5kitError("x")
    err = excinfo.value
    assert err.code is ExitCode.GENERIC
    assert str(err) == "x"


def test_isolated_home(tmp_path):
    assert Path.home().is_relative_to(tmp_path)
    assert Path(os.environ["XDG_CONFIG_HOME"]).is_relative_to(tmp_path)


def test_fake_forge_fixture(fake_forge):
    script = fake_forge(stdout="{}", exit_code=3)
    result = subprocess.run([script], capture_output=True, text=True, check=False)
    assert result.returncode == 3
    assert result.stdout == "{}"


def test_suite_transport_fixture(suite_transport):
    transport, seen = suite_transport({"installstatus": ["IDLE", "DONE:x"]})
    cmds = ["installstatus", "installstatus", "installstatus", "nope"]
    with httpx.Client(transport=transport) as client:
        replies = [client.get("http://ps5/api", params={"cmd": c}) for c in cmds]
    assert [r.status_code for r in replies] == [200, 200, 404, 404]
    assert [r.text for r in replies[:2]] == ["IDLE", "DONE:x"]
    assert [r.url.params["cmd"] for r in seen] == cmds
