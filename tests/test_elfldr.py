import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock, call

import pytest

from ps5kit import ExitCode, Ps5kitError, config, elfldr

HOST = "10.0.0.2"


@pytest.fixture
def cfg(tmp_path: Path) -> config.Config:
    suite = tmp_path / "suite.elf"
    kstuff = tmp_path / "kstuff.elf"
    suite.write_bytes(b"suite")
    kstuff.write_bytes(b"kstuff")
    return config.Config(host=HOST, suite_elf=suite, kstuff_elf=kstuff)


class Console:
    """Fake PS5 and clock; time only moves when the code under test sleeps."""

    def __init__(self, *, down: tuple[str, ...] = ()) -> None:
        self.down = down
        self.now = 0.0
        self.events: list[str] = []
        self.kstuff_sent = False

    def seams(self) -> dict[str, Callable[..., Any]]:
        return {
            "ping": self.ping,
            "tcp_open": self.tcp_open,
            "send": self.send,
            "sleep": self.sleep,
            "monotonic": lambda: self.now,
        }

    def _up(self, probe: str) -> bool:
        return not (self.kstuff_sent and probe in self.down)

    def ping(self, host: str) -> bool:
        self.events.append("ping")
        return self._up("ping")

    def tcp_open(self, host: str, port: int) -> bool:
        self.events.append(f"tcp {port}")
        return self._up(str(port))

    def send(self, host: str, path: Path) -> int:
        self.events.append(f"send {path.stem}")
        self.kstuff_sent = path.stem == "kstuff"
        return path.stat().st_size

    def sleep(self, seconds: float) -> None:
        self.events.append(f"sleep {seconds}")
        self.now += seconds


def failure(cfg: config.Config, **kwargs: Any) -> Ps5kitError:
    with pytest.raises(Ps5kitError) as caught:
        elfldr.bootstrap(cfg, **kwargs)
    return caught.value


def test_send_payload_bytes(tmp_path: Path):
    payload = tmp_path / "payload.elf"
    payload.write_bytes(bytes(range(256)) * 1024)
    received: list[bytes] = []

    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)

        def sink() -> None:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(5)
                chunks = list(iter(lambda: connection.recv(65536), b""))
            received.append(b"".join(chunks))

        thread = threading.Thread(target=sink)
        thread.start()
        sent = elfldr.send_payload("127.0.0.1", payload, server.getsockname()[1])
        thread.join(timeout=10)

    assert received == [payload.read_bytes()]
    assert sent == payload.stat().st_size


def test_refused_maps_to_12(tmp_path: Path):
    payload = tmp_path / "payload.elf"
    payload.write_bytes(b"elf")
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    with pytest.raises(Ps5kitError) as caught:
        elfldr.send_payload("127.0.0.1", payload, port)
    assert caught.value.code == ExitCode.NETWORK
    assert f"refused connection on 127.0.0.1:{port}" in str(caught.value)


@pytest.mark.parametrize("error", [TimeoutError(), OSError("no route to host")])
def test_send_socket_errors_map_to_12(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: OSError
):
    payload = tmp_path / "payload.elf"
    payload.write_bytes(b"elf")
    monkeypatch.setattr(socket, "create_connection", Mock(side_effect=error))
    with pytest.raises(Ps5kitError) as caught:
        elfldr.send_payload(HOST, payload)
    assert caught.value.code == ExitCode.NETWORK


def test_send_missing_file_exit_21_without_connecting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    connect = Mock()
    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(Ps5kitError) as caught:
        elfldr.send_payload(HOST, tmp_path / "absent.elf")
    assert caught.value.code == ExitCode.PAYLOAD_MISSING
    assert connect.call_count == 0


@pytest.mark.parametrize("missing", ["suite_elf", "kstuff_elf"])
def test_missing_payload_exit_21_before_any_send(cfg: config.Config, missing: str):
    getattr(cfg, missing).unlink()
    console = Console()
    error = failure(cfg, **console.seams())
    assert error.code == ExitCode.PAYLOAD_MISSING
    assert str(getattr(cfg, missing)) in str(error)
    assert console.events == []


def test_waits_for_9021_every_2s(cfg: config.Config):
    console = Console()
    sleep = Mock(side_effect=console.sleep)
    stop = RuntimeError("stop after the 9021 wait")
    seams = console.seams() | {
        "tcp_open": Mock(side_effect=[False, False, True]),
        "sleep": sleep,
        "send": Mock(side_effect=stop),
    }
    with pytest.raises(RuntimeError, match="stop after"):
        elfldr.bootstrap(cfg, **seams)
    assert sleep.call_args_list == [call(2), call(2)]


def test_9021_timeout_15(cfg: config.Config):
    console = Console()
    send = Mock()
    seams = console.seams() | {"tcp_open": Mock(return_value=False), "send": send}
    error = failure(cfg, wait_elfldr_secs=6, **seams)
    assert error.code == ExitCode.PANIC
    assert "6s" in str(error)
    assert console.now == 6
    assert send.call_count == 0


def test_order(cfg: config.Config):
    console = Console()
    elfldr.bootstrap(cfg, **console.seams())
    assert console.events[console.events.index("send suite") :] == [
        "send suite",
        "tcp 9113",
        "send kstuff",
        "sleep 25",
        "ping",
        "tcp 9113",
        "tcp 17382",
    ]


def test_9113_never_opens(cfg: config.Config):
    console = Console()
    seams = console.seams() | {"tcp_open": lambda host, port: port == 9021}
    error = failure(cfg, **seams)
    assert error.code == ExitCode.NETWORK
    assert console.now == 10
    assert "send kstuff" not in console.events


@pytest.mark.parametrize("probe", ["ping", "9113", "17382"])
def test_post_kstuff_drop_15(cfg: config.Config, probe: str):
    error = failure(cfg, **Console(down=(probe,)).seams())
    assert error.code == ExitCode.PANIC
    assert f"{probe} unreachable" in str(error)


def test_all_up_message(cfg: config.Config, capsys: pytest.CaptureFixture[str]):
    elfldr.bootstrap(cfg, **Console().seams())
    output = capsys.readouterr().err
    assert f"payload paths OK: suite={cfg.suite_elf}" in output
    assert "sent suite.elf (5 bytes)" in output
    assert "sent kstuff.elf (6 bytes)" in output
    assert "FPKG install will prove" in output
