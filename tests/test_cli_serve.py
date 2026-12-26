import socket
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from ps5kit import cli, config, net
from ps5kit.cli import serve

runner = CliRunner()

CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
FIXTURE = Path(__file__).parent / "fixtures" / "tiny.pkg.zip"


@pytest.fixture
def free_port() -> int:
    config.set_value("server.bind", "127.0.0.1")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def interrupt_after(
    monkeypatch: pytest.MonkeyPatch, action: Callable[[], None] = lambda: None
) -> None:
    def wait() -> None:
        action()
        raise KeyboardInterrupt

    monkeypatch.setattr(serve, "_wait", wait)


def invoke(pkg: Path, port: int, *extra: str):
    args = ["serve", str(pkg), "--host-ip", "127.0.0.1", "--port", str(port)]
    return runner.invoke(cli.app, [*args, *extra])


def test_serve_with_host_ip(free_port: int, monkeypatch: pytest.MonkeyPatch):
    interrupt_after(monkeypatch)

    result = invoke(FIXTURE, free_port)

    assert result.exit_code == 130
    assert f"http://127.0.0.1:{free_port}/{CID}.pkg" in result.output
    assert f"http://127.0.0.1:{free_port}/{CID}.crc" in result.output


def test_serve_without_zip_tail_uses_safe_stem_and_warns(
    tmp_path: Path, free_port: int, monkeypatch: pytest.MonkeyPatch
):
    pkg = tmp_path / "My Game & DLC.pkg"
    pkg.write_bytes(b"not a zip")
    interrupt_after(monkeypatch)

    result = invoke(pkg, free_port)

    assert result.exit_code == 130
    assert f"http://127.0.0.1:{free_port}/My_Game_DLC.pkg" in result.output
    assert ".crc" not in result.output
    assert "no zip-tail sidecar" in result.stderr


def test_serve_crc_override_served_verbatim(
    tmp_path: Path, free_port: int, monkeypatch: pytest.MonkeyPatch
):
    crc = tmp_path / "other.crc"
    crc.write_bytes(b"override-bytes")
    bodies: list[bytes] = []
    url = f"http://127.0.0.1:{free_port}/{CID}.crc"
    interrupt_after(
        monkeypatch,
        lambda: bodies.append(httpx.get(url, trust_env=False).content),
    )

    result = invoke(FIXTURE, free_port, "--crc", str(crc))

    assert result.exit_code == 130
    assert bodies == [b"override-bytes"]


def test_serve_missing_pkg_22(tmp_path: Path, free_port: int):
    assert invoke(tmp_path / "nope.pkg", free_port).exit_code == 22


def test_serve_missing_crc_path_22(tmp_path: Path, free_port: int):
    result = invoke(FIXTURE, free_port, "--crc", str(tmp_path / "nope.crc"))
    assert result.exit_code == 22


def test_serve_busy_port_14(free_port: int):
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", free_port))
        holder.listen()
        assert invoke(FIXTURE, free_port).exit_code == 14


def test_serve_port_in_use_exit_14(free_port: int, monkeypatch: pytest.MonkeyPatch):
    second = []

    def run_second() -> None:
        monkeypatch.setattr(serve, "_wait", lambda: None)
        second.append(invoke(FIXTURE, free_port))

    interrupt_after(monkeypatch, run_second)

    first = invoke(FIXTURE, free_port)

    assert first.exit_code == 130
    assert second[0].exit_code == 14
    assert str(free_port) in second[0].stderr


def test_serve_bind_zero_multi_iface_warning(
    free_port: int, monkeypatch: pytest.MonkeyPatch
):
    config.set_value("server.bind", "0.0.0.0")
    monkeypatch.setattr(net, "lan_interfaces", lambda: ["eth0", "wlan0"])
    interrupt_after(monkeypatch)

    result = invoke(FIXTURE, free_port)

    assert result.exit_code == 130
    assert "0.0.0.0" in result.stderr


def test_serve_bad_host_ip_exits_20(free_port: int, monkeypatch: pytest.MonkeyPatch):
    interrupt_after(monkeypatch)

    result = invoke(FIXTURE, free_port, "--host-ip", "not-an-ip")

    assert result.exit_code == 20
    assert "host_ip must be an IPv4 literal" in result.stderr
