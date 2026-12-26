import contextlib
import functools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from ps5kit import cli, server
from ps5kit import install as install_core
from ps5kit.suite import SuiteClient

FIXTURES = Path(__file__).parent / "fixtures"
CID = "UP0000-PPSA00000_00-PS5KITFIXTURE000"
DONE = f"DONE:{CID}"
ERROR = "ERROR:0x80B211CD:error|src=bgft|"
BLOCKED = "CHILD-BLOCKED"

CHILD = f"""
import functools, signal, sys
import httpx
from ps5kit import cli, install, server
from ps5kit.suite import SuiteClient

signal.signal(signal.SIGINT, signal.default_int_handler)
final = sys.argv.pop(1)
statuses = iter(["IDLE"])

def handle(request):
    cmd = request.url.params["cmd"]
    if cmd == "installstatus":
        return httpx.Response(200, text=next(statuses, final))
    return httpx.Response(200, text="STARTED" if cmd == "install" else "")

wait = server.wait_for_interrupt

def announced_wait():
    print("{BLOCKED}", file=sys.stderr, flush=True)
    wait()

server.wait_for_interrupt = announced_wait
transport = httpx.MockTransport(handle)
cli.make_suite = lambda cfg: SuiteClient(cfg.host, transport=transport)
if final.startswith(("DONE:", "ERROR:")):
    chain = install.install_chain
    install.install_chain = functools.partial(chain, sleep=lambda seconds: None)
cli.app()
"""


@pytest.fixture
def forge_on_path(
    tmp_path: Path,
    fake_forge: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., None]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))

    def make(exit_code: int = 0, **changes: Any) -> None:
        data = json.loads((FIXTURES / "inspect_clean.json").read_text())
        script = fake_forge(stdout=json.dumps(data | changes), exit_code=exit_code)
        shutil.move(script, bin_dir / "ps5-dump-forge")

    return make


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    return Path(shutil.copy(FIXTURES / "tiny.pkg.zip", tmp_path / "game.pkg"))


@pytest.fixture
def port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def net_args(port: int) -> list[str]:
    return ["--host", "127.0.0.1", "--host-ip", "127.0.0.1", "--port", str(port)]


@pytest.fixture
def suite(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[httpx.Request]]:
    """Patches the Suite and the poll sleep; the last status repeats forever."""

    def make(
        *statuses: str,
        sleep: Callable[[float], None] = lambda seconds: None,
        hook: Callable[[httpx.Request], None] = lambda request: None,
        down: bool = False,
    ) -> list[httpx.Request]:
        seen: list[httpx.Request] = []
        queue = list(statuses or ("IDLE", DONE))

        def handle(request: httpx.Request) -> httpx.Response:
            if down:
                raise httpx.ConnectError("refused", request=request)
            seen.append(request)
            hook(request)
            cmd = request.url.params["cmd"]
            if cmd == "installstatus":
                body = queue.pop(0) if len(queue) > 1 else queue[0]
                return httpx.Response(200, text=body)
            return httpx.Response(200, text="STARTED" if cmd == "install" else "")

        transport = httpx.MockTransport(handle)
        monkeypatch.setattr(
            cli, "make_suite", lambda c: SuiteClient(c.host or "", transport=transport)
        )
        chain = functools.partial(install_core.install_chain, sleep=sleep)
        monkeypatch.setattr(install_core, "install_chain", chain)
        return seen

    return make


def _install(*args: str) -> Any:
    return CliRunner().invoke(cli.app, ["install", *args])


def test_install_ok_exit_0(
    forge_on_path: Callable[..., None],
    suite: Callable[..., list[httpx.Request]],
    pkg: Path,
    net_args: list[str],
) -> None:
    forge_on_path()
    suite()
    result = _install(str(pkg), *net_args)
    assert result.exit_code == 0, result.output
    summary = result.output.index(f"Example Game ({CID}), firmware 13.60")
    assert summary < result.output.index("submitting http://")


@pytest.mark.parametrize("verbose", [True, False])
def test_install_names_the_forge_command_only_when_verbose(
    forge_on_path: Callable[..., None],
    suite: Callable[..., list[httpx.Request]],
    pkg: Path,
    net_args: list[str],
    fake_tty: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    verbose: bool,
) -> None:
    forge_on_path()
    suite()
    fake_tty(stderr=True)
    flags = ["--verbose"] if verbose else []

    cli.app(["install", str(pkg), *flags, *net_args], standalone_mode=False)

    assert ("ps5-dump-forge inspect " in capsys.readouterr().err) == verbose


def test_install_passes_every_flag_into_InstallOptions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, net_args: list[str]
) -> None:
    calls: list[tuple[Any, ...]] = []

    def capture(cfg: Any, pkgs: Any, opts: Any, **kwargs: Any) -> None:
        calls.append((pkgs, opts, kwargs["wait_for_interrupt"]))

    monkeypatch.setattr(install_core, "install_chain", capture)
    first, second = tmp_path / "b.pkg", tmp_path / "a.pkg"
    first.write_bytes(b"1")
    second.write_bytes(b"2")
    flags = ["--force", "--reinstall", "--strict-fw", "--keep-serving", "--verbose"]
    values = ["--crc", "path.crc", "--timeout-mins", "45"]
    result = _install(str(first), str(second), *flags, *values, *net_args)
    assert result.exit_code == 0, result.output
    expected = install_core.InstallOptions(
        force=True,
        reinstall=True,
        strict_fw=True,
        crc=Path("path.crc"),
        keep_serving=True,
        timeout_mins=45,
        verbose=True,
    )
    assert calls == [([first, second], expected, server.wait_for_interrupt)]


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("no host", 20),
        ("zero timeout", 20),
        ("negative timeout", 20),
        ("missing pkg", 22),
        ("port busy", 14),
        ("suite down", 12),
        ("forge failure", 30),
        ("gate", 10),
        ("crc with two pkgs", 1),
    ],
)
def test_install_exit_codes(
    forge_on_path: Callable[..., None],
    suite: Callable[..., list[httpx.Request]],
    pkg: Path,
    port: int,
    net_args: list[str],
    case: str,
    code: int,
) -> None:
    changes: dict[str, dict[str, Any]] = {
        "forge failure": {"exit_code": 1},
        "gate": {"findings": ["x"]},
    }
    forge_on_path(**changes.get(case, {}))
    suite(down=case == "suite down")
    args = {
        "no host": [str(pkg)],
        "zero timeout": [str(pkg), "--timeout-mins", "0", *net_args],
        "negative timeout": [str(pkg), "--timeout-mins", "-1", *net_args],
        "missing pkg": [str(pkg.parent / "missing.pkg"), *net_args],
        "crc with two pkgs": [str(pkg), str(pkg), "--crc", str(pkg), *net_args],
    }.get(case, [str(pkg), *net_args])
    with socket.socket() as blocker:
        if case == "port busy":
            blocker.bind(("0.0.0.0", port))
            blocker.listen()
        result = _install(*args)
    assert result.exit_code == code, result.output


def test_install_ctrl_c_exits_130(
    forge_on_path: Callable[..., None],
    suite: Callable[..., list[httpx.Request]],
    pkg: Path,
    net_args: list[str],
) -> None:
    def interrupt(seconds: float) -> None:
        raise KeyboardInterrupt

    forge_on_path()
    suite(sleep=interrupt)
    result = _install(str(pkg), *net_args)
    assert result.exit_code == 130
    assert "mid-flight" in result.output


def test_install_help_has_no_out_option(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    result = _install("--help")
    assert result.exit_code == 0
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--timeout-mins" in plain
    assert "--out" not in plain
    assert _install("x.pkg", "-o", "y").exit_code == 2


def test_install_rewrites_basename_to_content_id(
    forge_on_path: Callable[..., None],
    suite: Callable[..., list[httpx.Request]],
    tmp_path: Path,
    port: int,
    net_args: list[str],
) -> None:
    source = tmp_path / "weird name & spaces.pkg"
    shutil.copy(FIXTURES / "tiny.pkg.zip", source)
    served: list[bytes] = []

    def fetch(request: httpx.Request) -> None:
        if request.url.params["cmd"] == "install":
            url = request.url.params["arg"]
            served.append(httpx.get(url, trust_env=False).content)

    forge_on_path()
    seen = suite(hook=fetch)
    result = _install(str(source), *net_args)
    assert result.exit_code == 0, result.output
    [url] = [str(r.url) for r in seen if r.url.params["cmd"] == "install"]
    assert url.endswith(f"&arg=http%3A%2F%2F127.0.0.1%3A{port}%2F{CID}.pkg")
    assert not any(part in url for part in ("weird", "spaces", "%20", "%26"))
    assert served == [source.read_bytes()]


@contextlib.contextmanager
def _spawned(final: str, *args: str) -> Iterator["subprocess.Popen[str]"]:
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, final, "install", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    watchdog = threading.Timer(20, child.kill)
    watchdog.start()
    try:
        yield child
    finally:
        watchdog.cancel()
        child.kill()
        child.wait()


def _interrupt_at(child: "subprocess.Popen[str]", marker: str) -> str:
    assert child.stderr is not None
    seen = ""
    while marker not in seen:
        line = child.stderr.readline()
        assert line, f"child ended before {marker!r}:\n{seen}"
        seen += line
    with pytest.raises(subprocess.TimeoutExpired):
        child.wait(timeout=0.3)
    os.kill(child.pid, signal.SIGINT)
    seen += child.stderr.read()
    child.wait()
    return seen


def test_install_sigint_during_transfer_exits_130(
    forge_on_path: Callable[..., None], pkg: Path, net_args: list[str]
) -> None:
    forge_on_path()
    with _spawned("PROGRESS:transferring: 10", str(pkg), *net_args) as child:
        stderr = _interrupt_at(child, "submitting ")
    assert child.returncode == 130, stderr
    assert "install was mid-flight" in stderr


def test_install_keep_serving_success_blocks_until_ctrlc(
    forge_on_path: Callable[..., None], pkg: Path, net_args: list[str]
) -> None:
    forge_on_path()
    with _spawned(DONE, str(pkg), "--keep-serving", *net_args) as child:
        stderr = _interrupt_at(child, BLOCKED)
    assert child.returncode == 0, stderr


def test_install_keep_serving_error_blocks_until_ctrlc(
    forge_on_path: Callable[..., None], pkg: Path, net_args: list[str]
) -> None:
    forge_on_path()
    with _spawned(ERROR, str(pkg), "--keep-serving", *net_args) as child:
        stderr = _interrupt_at(child, BLOCKED)
    assert child.returncode == 11, stderr
