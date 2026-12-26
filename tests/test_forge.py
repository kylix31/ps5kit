import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ps5kit import ExitCode, Ps5kitError, forge, install, ui

FIXTURES = Path(__file__).parent / "fixtures"


def _clean() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "inspect_clean.json").read_text())
    return data


def _require_gate(info: forge.Inspection) -> None:
    install.require_gate(
        install.evaluate_gate(info, console_fw="14.20", strict_fw=False)
    )


def test_parse_clean_fixture() -> None:
    info = forge.parse_inspect((FIXTURES / "inspect_clean.json").read_text())
    assert info == forge.Inspection(
        kind="pkg",
        title_name="Example Game",
        title_id="PPSA00000",
        content_id="UP0000-PPSA00000_00-PS5KITFIXTURE000",
        version="01.000.000",
        firmware="13.60",
        backport=(),
        emulators=(),
        findings=(),
        total_bytes=1073741824,
        ps4_kind=False,
    )


def test_parse_tolerates_unknown_keys_and_null_firmware() -> None:
    data = {**_clean(), "firmware": None, "brand_new_key": [1]}
    assert forge.parse_inspect(json.dumps(data)).firmware is None


def test_parse_flattens_emulators_to_name_at_path() -> None:
    info = forge.parse_inspect((FIXTURES / "inspect_emulator.json").read_text())
    assert info.emulators == ("Other@fakelib/libScePsml.sprx",)


def test_inspect_maps_snake_case() -> None:
    text = (FIXTURES / "forge_inspect_sample.json").read_text()
    required = {
        "kind",
        "title_name",
        "title_id",
        "content_id",
        "version",
        "firmware",
        "backport",
        "emulators",
        "findings",
        "total_bytes",
    }
    assert required <= json.loads(text).keys()
    info = forge.parse_inspect(text)
    assert info.findings == ()
    assert info.title_name == "Example Game"


def _bad_outputs() -> dict[str, str]:
    base = _clean()
    variants: dict[str, object] = {
        "no_emulators": {k: v for k, v in base.items() if k != "emulators"},
        "no_findings": {k: v for k, v in base.items() if k != "findings"},
        "no_backport": {k: v for k, v in base.items() if k != "backport"},
        "no_kind": {k: v for k, v in base.items() if k != "kind"},
        "no_firmware": {k: v for k, v in base.items() if k != "firmware"},
        "no_ps4_kind": {k: v for k, v in base.items() if k != "ps4_kind"},
        "findings_is_string": {**base, "findings": "x"},
        "findings_of_ints": {**base, "findings": [1]},
        "emulator_not_object": {**base, "emulators": ["Other"]},
        "total_bytes_is_string": {**base, "total_bytes": "1"},
        "title_name_is_int": {**base, "title_name": 1},
        "firmware_not_numeric": {**base, "firmware": "seven"},
        "content_id_null": {**base, "content_id": None},
        "content_id_parent": {**base, "content_id": "../x"},
        "content_id_slash": {**base, "content_id": "a/b"},
        "top_level_list": [],
    }
    return {name: json.dumps(value) for name, value in variants.items()} | {
        "non_json": "not json"
    }


@pytest.mark.parametrize("name", _bad_outputs())
def test_fail_closed_30_on_bad_output(
    name: str, fake_forge: Callable[..., Path]
) -> None:
    binary = fake_forge(stdout=_bad_outputs()[name])
    with pytest.raises(Ps5kitError) as caught:
        forge.inspect_pkg(str(binary), Path("x.pkg"), trace=lambda _: None)
    assert caught.value.code == ExitCode.FORGE


@pytest.mark.parametrize("key", ["firmware", "ps4_kind"])
def test_missing_gate_key_is_named(key: str) -> None:
    data = {k: v for k, v in _clean().items() if k != key}
    with pytest.raises(Ps5kitError, match=f"missing key: {key}") as caught:
        forge.parse_inspect(json.dumps(data))
    assert caught.value.code == ExitCode.FORGE


def test_fail_closed_30_on_nonzero_exit(fake_forge: Callable[..., Path]) -> None:
    binary = fake_forge(stdout="boom", exit_code=1)
    with pytest.raises(Ps5kitError) as caught:
        forge.inspect_pkg(str(binary), Path("x.pkg"), trace=lambda _: None)
    assert caught.value.code == ExitCode.FORGE
    assert "exit 1" in str(caught.value)
    assert "boom" in str(caught.value)


def test_fail_closed_30_on_non_executable_and_non_utf8(tmp_path: Path) -> None:
    script = tmp_path / "forge"
    script.write_text("#!/bin/sh\nprintf '\\377'\n")
    for mode in (0o644, 0o755):
        script.chmod(mode)
        with pytest.raises(Ps5kitError) as caught:
            forge.inspect_pkg(str(script), Path("x.pkg"), trace=lambda _: None)
        assert caught.value.code == ExitCode.FORGE


def test_forge_missing_binary_exit_30(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(Ps5kitError) as caught:
        forge.inspect_pkg("ps5-dump-forge", Path("x.pkg"), trace=lambda _: None)
    assert caught.value.code == ExitCode.FORGE
    assert "ps5-dump-forge" in str(caught.value)


def test_argv_and_stderr_not_captured(
    fake_forge: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    binary = fake_forge(stdout=json.dumps(_clean()), stderr="forge says hi")
    seen: list[list[str]] = []
    real_run = subprocess.run

    def spy(argv: list[str], **kwargs: Any) -> Any:
        seen.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    traced: list[str] = []
    forge.inspect_pkg(str(binary), Path("a.pkg"), trace=traced.append)
    assert seen == [[str(binary), "inspect", "--json", "a.pkg"]]
    assert "forge says hi" in capfd.readouterr().err
    assert traced == [f"{binary} inspect a.pkg -> 0"]


def test_gate_rejects_emulators_and_findings() -> None:
    info = forge.parse_inspect(json.dumps(_clean()))
    for bad in (replace(info, emulators=("Other",)), replace(info, findings=("x",))):
        with pytest.raises(Ps5kitError) as caught:
            _require_gate(bad)
        assert caught.value.code == ExitCode.GATE


def test_gate_rejects_wrong_kind() -> None:
    info = forge.parse_inspect(json.dumps(_clean()))
    for bad in (replace(info, kind="folder"), replace(info, ps4_kind=True)):
        with pytest.raises(Ps5kitError) as caught:
            _require_gate(bad)
        assert caught.value.code == ExitCode.GATE


@pytest.mark.skipif(
    not (os.environ.get("PS5KIT_DUMP_FORGE") and os.environ.get("PS5KIT_REAL_PKG")),
    reason="needs PS5KIT_DUMP_FORGE and PS5KIT_REAL_PKG",
)
def test_real_binary_contract() -> None:
    info = forge.inspect_pkg(
        os.environ["PS5KIT_DUMP_FORGE"],
        Path(os.environ["PS5KIT_REAL_PKG"]),
        trace=lambda _: None,
    )
    assert info.content_id


def _convert(
    binary: Path | str,
    *,
    events: list[tuple[str, int, int]] | None = None,
    traced: list[str] | None = None,
    **options: Any,
) -> None:
    forge.convert(
        str(binary),
        Path("dump"),
        Path("out.pkg"),
        on_progress=lambda *args: None if events is None else events.append(args),
        trace=(lambda _: None) if traced is None else traced.append,
        **options,
    )


DONE_OK = '{"kind":"done","job":1,"result":{"Ok":{}}}\n'


@pytest.mark.parametrize(
    ("options", "kraken", "tail"),
    [
        ({}, "fast", []),
        ({"threads": 4, "kraken": "smallest"}, "smallest", ["--threads", "4"]),
    ],
)
def test_convert_argv(
    fake_forge: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    options: dict[str, Any],
    kraken: str,
    tail: list[str],
) -> None:
    binary = fake_forge(stdout=DONE_OK)
    seen: list[list[str]] = []
    real_popen = subprocess.Popen

    def spy(argv: list[str], **kwargs: Any) -> Any:
        seen.append(argv)
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    _convert(binary, **options)
    head = [str(binary), "convert", "dump", "--to", "pkg", "--kraken", kraken]
    assert seen == [[*head, "-o", "out.pkg", *tail]]


def test_convert_progress_from_fixture(fake_forge: Callable[..., Path]) -> None:
    text = (FIXTURES / "convert_events.jsonl").read_text()
    lines = [json.loads(line) for line in text.splitlines()]
    events: list[tuple[str, int, int]] = []
    traced: list[str] = []
    _convert(fake_forge(stdout=text), events=events, traced=traced)
    assert events == [
        (e["stage"], e["done"], e["total"]) for e in lines if e["kind"] == "progress"
    ]
    assert events[0] == ("scan", 0, 0)
    assert traced == [ui.safe(e["line"]) for e in lines if e["kind"] == "log"]


def test_non_json_line_is_forwarded_not_fatal(
    fake_forge: Callable[..., Path],
) -> None:
    noise = ["warning: \x1b[31m[bold]oops[/bold]", "42", '{"kind":"progress"}']
    traced: list[str] = []
    _convert(fake_forge(stdout="\n".join(noise) + "\n" + DONE_OK), traced=traced)
    assert traced == [ui.safe(line) for line in noise]


@pytest.mark.parametrize(
    ("stdout", "exit_code", "message"),
    [
        ("", 2, r"convert failed \(exit 2\)$"),
        (DONE_OK, 2, r"convert failed \(exit 2\)$"),
        ('{"kind":"done","result":{"Err":"x"}}\n', 0, "^convert failed: x$"),
        ('{"kind":"done","result":{"Err":"x"}}\n', 2, r"convert failed \(exit 2\): x"),
        (
            '{"kind":"done","result":{"Err":"\\u001b[31mx\\u0007"}}\n',
            0,
            "convert failed: x",
        ),
        ("", 0, "without done.Ok"),
    ],
)
def test_convert_failures_30(
    fake_forge: Callable[..., Path],
    capfd: pytest.CaptureFixture[str],
    stdout: str,
    exit_code: int,
    message: str,
) -> None:
    binary = fake_forge(stdout=stdout, exit_code=exit_code, stderr="forge says hi")
    with pytest.raises(Ps5kitError, match=message) as caught:
        _convert(binary)
    assert caught.value.code == ExitCode.FORGE
    assert "\x1b" not in str(caught.value)
    assert "forge says hi" in capfd.readouterr().err


@pytest.mark.parametrize("name", ["missing", "not-executable"])
def test_convert_unrunnable_binary_30(tmp_path: Path, name: str) -> None:
    (tmp_path / "not-executable").write_text("")
    with pytest.raises(Ps5kitError, match=name) as caught:
        _convert(tmp_path / name)
    assert caught.value.code == ExitCode.FORGE


_STUBBORN_CHILD = """#!{python}
import os, signal, time
def note(*_):
    with open({log!r}, "a") as f:
        f.write("int\\n")
    if {obeys}:
        raise SystemExit(130)
signal.signal(signal.SIGINT, note)
with open({pid!r}, "w") as f:
    f.write(str(os.getpid()))
print('{{"kind":"progress","stage":"compress","done":1,"total":2}}', flush=True)
time.sleep(20)
"""


def _stubborn_child(tmp_path: Path, *, obeys: bool) -> tuple[Path, Path, Path]:
    log, pid = tmp_path / "signals", tmp_path / "pid"
    script = tmp_path / "forge"
    script.write_text(
        _STUBBORN_CHILD.format(
            python=sys.executable, log=str(log), pid=str(pid), obeys=obeys
        )
    )
    script.chmod(0o755)
    return script, log, pid


@pytest.mark.parametrize("obeys", [True, False])
def test_interrupt_waits_for_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, obeys: bool
) -> None:
    assert forge._GRACE_S == 30
    monkeypatch.setattr(forge, "_GRACE_S", 2)
    script, log, pid = _stubborn_child(tmp_path, obeys=obeys)
    groups: list[int] = []

    def interrupt(*_: object) -> None:
        groups.append(os.getpgid(int(pid.read_text())))
        raise KeyboardInterrupt

    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        forge.convert(
            str(script),
            Path("dump"),
            Path("out.pkg"),
            on_progress=interrupt,
            trace=lambda _: None,
        )
    elapsed = time.monotonic() - started
    assert elapsed < 2 if obeys else 2 <= elapsed < 10
    assert groups != [os.getpgrp()]
    assert log.read_text() == "int\n"
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


def _unhandled(*_: object) -> None:
    raise AssertionError("convert installed no handler")


@pytest.mark.parametrize("signum", [signal.SIGHUP, signal.SIGTERM])
def test_convert_sigterm_propagates_to_child(
    tmp_path: Path, signum: signal.Signals
) -> None:
    """A sentinel handler keeps a regression from killing the test run itself."""
    script, log, pid = _stubborn_child(tmp_path, obeys=True)

    def kill_self(*_: object) -> None:
        os.kill(os.getpid(), signum)
        time.sleep(5)

    previous = signal.signal(signum, _unhandled)
    try:
        with pytest.raises(KeyboardInterrupt):
            forge.convert(
                str(script),
                Path("dump"),
                Path("out.pkg"),
                on_progress=kill_self,
                trace=lambda _: None,
            )
        assert signal.getsignal(signum) is _unhandled
    finally:
        signal.signal(signum, previous)
    assert log.read_text() == "int\n"
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


def test_convert_keeps_an_ignored_sighup_ignored(
    fake_forge: Callable[..., Path],
) -> None:
    text = '{"kind":"progress","stage":"scan","done":0,"total":0}\n' + DONE_OK
    seen: list[object] = []
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        forge.convert(
            str(fake_forge(stdout=text)),
            Path("dump"),
            Path("out.pkg"),
            on_progress=lambda *_: seen.append(signal.getsignal(signal.SIGHUP)),
            trace=lambda _: None,
        )
    finally:
        signal.signal(signal.SIGHUP, previous)
    assert seen == [signal.SIG_IGN]


def test_convert_leaves_stderr_inherited_by_default(
    fake_forge: Callable[..., Path], capfd: pytest.CaptureFixture[str]
) -> None:
    traced: list[str] = []
    _convert(fake_forge(stdout=DONE_OK, stderr="forge says hi"), traced=traced)
    assert capfd.readouterr().err == "forge says hi"
    assert traced == []


def test_convert_relays_stderr_line_by_line_on_request(
    fake_forge: Callable[..., Path], capfd: pytest.CaptureFixture[str]
) -> None:
    traced: list[str] = []
    binary = fake_forge(stdout=DONE_OK, stderr="one [x]\ntwo\x1b[2J")
    _convert(binary, traced=traced, relay_stderr=True)
    assert capfd.readouterr().err == ""
    assert traced == [ui.safe("one [x]"), "two[2J"]


def test_convert_keeps_draining_stderr_when_the_trace_breaks(
    fake_forge: Callable[..., Path],
) -> None:
    def broken(_: str) -> None:
        raise OSError("terminal is gone")

    forge.convert(
        str(fake_forge(stdout=DONE_OK, stderr="line\n" * 40_000)),
        Path("dump"),
        Path("out.pkg"),
        on_progress=lambda *_: None,
        trace=broken,
        relay_stderr=True,
    )
