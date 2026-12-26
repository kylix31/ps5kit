"""Payload delivery to the elfldr socket and the post-jailbreak bootstrap sequence."""

import contextlib
import socket
import time
from collections.abc import Callable
from pathlib import Path

from ps5kit import ExitCode, Ps5kitError, config, net, ui
from ps5kit.steps import Step

_RUN_ELNINO = "check ps5kit status; if the console is up, run elnino on it again"
_SET_PAYLOADS = "put the file there, or set payloads.suite_elf and payloads.kstuff_elf"


def send_payload(host: str, path: Path, port: int = 9021, timeout: float = 10.0) -> int:
    """Shutdown the write side so the elfldr sees EOF and proceeds to exec."""
    try:
        payload = path.read_bytes()
    except OSError as err:
        message = f"payload not found: {path} ({err.strerror})"
        raise Ps5kitError(
            message, ExitCode.PAYLOAD_MISSING, next_step=_SET_PAYLOADS
        ) from err
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
    except ConnectionRefusedError as err:
        message = f"elfldr refused connection on {host}:{port}"
        raise Ps5kitError(message, ExitCode.NETWORK, next_step=_RUN_ELNINO) from err
    except TimeoutError as err:
        message = "elfldr timed out"
        raise Ps5kitError(message, ExitCode.NETWORK, next_step=_RUN_ELNINO) from err
    except OSError as err:
        message = f"elfldr send to {host}:{port} failed: {err}"
        raise Ps5kitError(message, ExitCode.NETWORK, next_step=_RUN_ELNINO) from err
    return len(payload)


def _opens_within(
    probe: Callable[[], bool],
    seconds: float,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> bool:
    start = monotonic()
    while not probe():
        if monotonic() - start >= seconds:
            return False
        sleep(2)
    return True


def bootstrap(
    cfg: config.Config,
    *,
    wait_elfldr_secs: int = 120,
    trace: Callable[[str], None] = ui.trace,
    ping: Callable[[str], bool] = net.ping,
    tcp_open: Callable[[str, int], bool] = net.tcp_open,
    send: Callable[[str, Path], int] = send_payload,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    step: Step = contextlib.nullcontext,
) -> None:
    """Kwarg seams let tests replace the clock, sockets and ping."""
    host = config.require_host(cfg)
    with step("payload files found"):
        for path in (cfg.suite_elf, cfg.kstuff_elf):
            if not path.is_file():
                message = f"payload not found: {path}"
                raise Ps5kitError(
                    message, ExitCode.PAYLOAD_MISSING, next_step=_SET_PAYLOADS
                )
        paths = f"suite={cfg.suite_elf}, kstuff={cfg.kstuff_elf}"
        trace(ui.safe(f"payload paths OK: {paths}"))

    with step("port 9021 open"):
        elfldr_up = _opens_within(
            lambda: tcp_open(host, 9021), wait_elfldr_secs, sleep, monotonic
        )
        if not elfldr_up:
            raise Ps5kitError(
                f"elfldr socket (9021) did not open within {wait_elfldr_secs}s",
                ExitCode.PANIC,
                next_step=_RUN_ELNINO,
            )
    with step("Suite payload sent"):
        trace(ui.safe(f"sent suite.elf ({send(host, cfg.suite_elf)} bytes)"))
    with step("port 9113 open"):
        if not _opens_within(lambda: tcp_open(host, 9113), 10, sleep, monotonic):
            raise Ps5kitError(
                "suite control socket (9113) did not open within 10s",
                ExitCode.NETWORK,
                next_step=(
                    "download the Suite payload again; its first v8.2.0 upload "
                    "does not start on 14.20"
                ),
            )
    with step("kstuff payload sent"):
        trace(ui.safe(f"sent kstuff.elf ({send(host, cfg.kstuff_elf)} bytes)"))

    with step("console still up"):
        sleep(25)
        probes = {
            "ping": ping(host),
            "9113": tcp_open(host, 9113),
            "17382": tcp_open(host, 17382),
        }
        down = ", ".join(name for name, up in probes.items() if not up)
        if down:
            raise Ps5kitError(
                f"post-kstuff drop: {down} unreachable",
                ExitCode.PANIC,
                next_step=(
                    "ps5kit status; if ping is down, the console crashed: "
                    "ps5kit recover"
                ),
            )
    trace(ui.safe("bootstrap OK. FPKG install will prove the chain end-to-end"))
