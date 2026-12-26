"""Wrapper of `ps5-dump-forge inspect` and `convert`; anything unexpected fails closed."""

import contextlib
import json
import os
import re
import signal
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from ps5kit import ExitCode, Ps5kitError, sidecar, signals, ui

_FIRMWARE = re.compile(r"\d+(\.\d+)*")
_GRACE_S = 30


@dataclass(frozen=True)
class Inspection:
    kind: str
    title_name: str | None
    title_id: str | None
    content_id: str
    version: str | None
    firmware: str | None
    backport: tuple[str, ...]
    emulators: tuple[str, ...]
    findings: tuple[str, ...]
    total_bytes: int | None
    ps4_kind: bool


def _typed(value: Any, kind: type, key: str) -> Any:
    if not isinstance(value, kind):
        raise TypeError(f"{key} is not {kind.__name__}")
    return value


def _optional(data: dict[str, Any], key: str, kind: type) -> Any:
    value = data.get(key)
    return None if value is None else _typed(value, kind, key)


def _strings(data: dict[str, Any], key: str) -> tuple[str, ...]:
    return tuple(_typed(item, str, key) for item in _typed(data[key], list, key))


def _emulator(item: Any) -> str:
    entry = _typed(item, dict, "emulators")
    name = _typed(entry["name"], str, "name")
    return f"{name}@{_typed(entry['path'], str, 'path')}"


def parse_inspect(text: str) -> Inspection:
    """The gate inputs are required keys so a schema change can never pass it."""
    try:
        data = _typed(json.loads(text), dict, "top level")
        firmware = data["firmware"]
        if firmware is not None and not _FIRMWARE.fullmatch(
            _typed(firmware, str, "firmware")
        ):
            raise ValueError(f"invalid firmware: {firmware!r}")
        return Inspection(
            kind=_typed(data["kind"], str, "kind"),
            title_name=_optional(data, "title_name", str),
            title_id=_optional(data, "title_id", str),
            content_id=sidecar.validate_content_id(data["content_id"]),
            version=_optional(data, "version", str),
            firmware=firmware,
            backport=_strings(data, "backport"),
            emulators=tuple(
                _emulator(item) for item in _typed(data["emulators"], list, "emulators")
            ),
            findings=_strings(data, "findings"),
            total_bytes=_optional(data, "total_bytes", int),
            ps4_kind=bool(data["ps4_kind"]),
        )
    except KeyError as err:
        raise Ps5kitError(
            f"inspect json missing key: {err.args[0]}", ExitCode.FORGE
        ) from err
    except (TypeError, ValueError) as err:
        raise Ps5kitError(f"bad inspect json: {err}", ExitCode.FORGE) from err


def _not_found(binary: str) -> Ps5kitError:
    return Ps5kitError(
        f"binary not found: {binary}",
        ExitCode.FORGE,
        next_step="install ps5-dump-forge, or set tools.dump_forge",
    )


def inspect_pkg(binary: str, pkg: Path, *, trace: Callable[[str], None]) -> Inspection:
    """stderr stays inherited so the binary's own diagnostics reach the user live."""
    try:
        done = subprocess.run(
            [binary, "inspect", "--json", str(pkg)],
            stdout=subprocess.PIPE,
            encoding="utf-8",
            check=False,
        )
    except FileNotFoundError as err:
        raise _not_found(binary) from err
    except (OSError, UnicodeDecodeError) as err:
        raise Ps5kitError(f"{binary} failed: {err}", ExitCode.FORGE) from err
    trace(ui.safe(f"{binary} inspect {pkg} -> {done.returncode}"))
    if done.returncode != 0:
        raise Ps5kitError(
            f"{binary} failed (exit {done.returncode}): {done.stdout[:200]!r}",
            ExitCode.FORGE,
        )
    return parse_inspect(done.stdout)


def _follow(
    lines: IO[str],
    on_progress: Callable[[str, int, int], None],
    trace: Callable[[str], None],
) -> tuple[bool, str | None]:
    """Unknown or noisy lines are forwarded: they must not abort a long conversion."""
    ok, failure = False, None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        match event:
            case {
                "kind": "progress",
                "stage": str(stage),
                "done": int(done),
                "total": int(total),
            }:
                on_progress(stage, done, total)
            case {"kind": "log", "line": str(text)}:
                trace(ui.safe(text))
            case {"kind": "done", "result": {"Ok": _}}:
                ok = True
            case {"kind": "done", "result": {"Err": message}}:
                failure = ui.strip(str(message))
            case {"kind": "stages"}:
                pass
            case _:
                trace(ui.safe(line.rstrip("\n")))
    return ok, failure


def _stop(proc: subprocess.Popen[str]) -> None:
    """Signals once and keeps draining so a full pipe cannot stall the child's cleanup."""
    proc.send_signal(signal.SIGINT)
    try:
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.communicate(timeout=_GRACE_S)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


@contextlib.contextmanager
def _relayed(trace: Callable[[str], None]) -> Iterator[int]:
    """A pipe of our own, because `communicate` in `_stop` would read Popen's.

    It is drained even if `trace` fails: a full pipe would stall the conversion.
    """
    source, sink = os.pipe()

    def pump() -> None:
        with open(source, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                with contextlib.suppress(Exception):
                    trace(ui.safe(line.rstrip("\n")))

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        yield sink
    finally:
        os.close(sink)
        reader.join(timeout=1)


@signals.hangup_as_interrupt()
def convert(
    binary: str,
    folder: Path,
    out: Path,
    *,
    kraken: str = "fast",
    threads: int | None = None,
    on_progress: Callable[[str, int, int], None],
    trace: Callable[[str], None],
    relay_stderr: bool = False,
) -> None:
    """The child gets its own session so a terminal Ctrl-C reaches it only once, via us.

    `relay_stderr` is for a live display, which erases text it did not print itself.
    """
    argv = [binary, "convert", str(folder), "--to", "pkg", "--kraken", kraken]
    argv += ["-o", str(out), *(["--threads", str(threads)] if threads else [])]
    with _relayed(trace) if relay_stderr else contextlib.nullcontext() as stderr:
        try:
            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=stderr,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
        except FileNotFoundError as err:
            raise _not_found(binary) from err
        except OSError as err:
            raise Ps5kitError(f"{binary} failed: {err}", ExitCode.FORGE) from err
        with proc:
            try:
                assert proc.stdout is not None
                ok, failure = _follow(proc.stdout, on_progress, trace)
                code = proc.wait()
            except BaseException:
                _stop(proc)
                raise
    if failure is not None or code != 0:
        status = f" (exit {code})" if code != 0 else ""
        reason = "" if failure is None else f": {failure}"
        raise Ps5kitError(f"convert failed{status}{reason}", ExitCode.FORGE)
    if not ok:
        raise Ps5kitError("convert ended without done.Ok", ExitCode.FORGE)
