"""Install chain: the helpers that decide and stage, and `install_chain` that runs them.

Helpers, some of which touch the filesystem or the network: check_readable, stage_pkg,
resolve_host_ip, classify, error_hint and evaluate_gate. This is
not the CLI, the Suite client or the range server, and it never retries a failed install.
"""

import contextlib
import lzma
import math
import os
import re
import shlex
import tempfile
import threading
import time
import zipfile
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from ps5kit import ExitCode, Ps5kitError, config, effects, net, server, sidecar, ui
from ps5kit.forge import Inspection
from ps5kit.job import Job
from ps5kit.suite import InstallStatus, SuiteClient, build_url

ISSUES_URL = "https://github.com/kylix31/ps5kit/issues"

_POLL_SECS = 15.0
_SILENT_SECS = 300.0
_STALL_SECS = 600.0
_PAUSE_SECS = 3600.0
_WHOLE_PCT = 99
_TRANSFERRING = "transferring"
_UNWATCHED_CODES = frozenset({0x80EE0002, 0x80EE0007})
_MID_FLIGHT = (
    "install was mid-flight; the PS5 may still finish or error. Check `ps5kit status`"
)
_UNSTAGEABLE = (
    OSError,
    ValueError,
    RuntimeError,
    EOFError,
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
)
_HEX = re.compile(r"0x[0-9A-Fa-f]{1,8}")
_ANOTHER_PKG = (
    "use another PKG, or rebuild it with ps5kit convert from a folder dump "
    "without those files"
)
_KEEP_FIRMWARE = (
    "do not move the console to newer firmware, which removes the jailbreak"
)
_NEWER_FIRMWARE = f"check ps5.firmware, or run it without --strict-fw; {_KEEP_FIRMWARE}"
_LOST_INSTALLER = (
    "the Suite lost the console's installer; close any open game and run "
    "`ps5kit bootstrap` (it can crash the console); if it comes back, restart the "
    "console and run elnino again"
)
_HINTS = {
    0x80B211CD: (
        "PlayGo CRC mismatch: missing or wrong `.crc` sidecar; "
        "ensure the PKG has a trailing ZIP, or pass `--crc PATH`"
    ),
    0x80B21106: (
        "CRC chunk mismatch; same remediation as 0x80B211CD, verify the CRC file bytes"
    ),
    0xFFFFFFFE: _LOST_INSTALLER,
    0x80EE0006: _LOST_INSTALLER,
}
_BUSY = "install already running"
_BUSY_HINT = (
    "follow it with `ps5kit status`; if no ps5kit is serving it, its download has "
    "lost its source and can take up to 60 minutes to clear"
)
_DIGITAL_HINT = (
    "PKG likely carries `fakelib/libScePsml.sprx` or a similar backport runtime; "
    "run `ps5kit inspect` and check `emulators`/`findings`; "
    "a rebuild with `ps5kit convert` from a folder dump without the emulator files "
    "usually fixes it"
)


class Outcome(Enum):
    """UNWATCHED: the Suite no longer knows, which says nothing about the install.

    It stops after 1800 polls (0x80EE0002, about 60 minutes) or 5 lost ones (0x80EE0007),
    and a Suite that was loaded again knows no install at all (IDLE).
    """

    PENDING = auto()
    UNWATCHED = auto()
    DONE = auto()
    FAILED = auto()


def check_readable(pkg: Path) -> None:
    if not (os.path.isfile(pkg) and os.access(pkg, os.R_OK)):
        raise Ps5kitError(
            f"pkg not readable: {pkg}",
            ExitCode.PKG_UNREADABLE,
            next_step="ps5kit convert FOLDER -o OUT.pkg" if pkg.is_dir() else None,
        )


def stage_pkg(
    staging_dir: Path, pkg: Path, content_id: str, crc: Path | None
) -> dict[str, Path]:
    """Symlinks only, so the source is never copied or modified."""
    sidecar.validate_content_id(content_id)
    staging_dir.mkdir(parents=True, exist_ok=True)
    routes: dict[str, Path] = {}
    for suffix, source in ((".pkg", pkg), (".crc", crc)):
        if source is None:
            continue
        target = source.resolve()
        link = staging_dir / f"{content_id}{suffix}"
        if link.is_symlink():
            link.unlink()
        link.symlink_to(target)
        routes[f"/{link.name}"] = link
    return routes


def resolve_host_ip(cfg: config.Config) -> str:
    return cfg.host_ip or net.local_ip_for(config.require_host(cfg))


def classify(
    status: InstallStatus, expected_content_id: str, stale: str | None
) -> tuple[Outcome, str | None]:
    """A terminal reply equal to `stale` is a prior job's: ignore it once.

    The returned baseline replaces the caller's, so the next identical reply counts.
    """
    if status.state == "idle":
        return Outcome.UNWATCHED, stale
    if status.state not in ("done", "error"):
        return Outcome.PENDING, stale
    if status.raw == stale:
        return Outcome.PENDING, None
    if status.code in _UNWATCHED_CODES:
        return Outcome.UNWATCHED, stale
    if status.state == "error":
        return Outcome.FAILED, stale
    if status.content_id == expected_content_id:
        return Outcome.DONE, stale
    return Outcome.PENDING, stale


def error_hint(raw: str) -> str:
    """0x80EE0001 is only diagnosed for `src=digital`; other sources stay unknown."""
    found = _HEX.search(raw)
    code = int(found[0], 16) if found else None
    if code == 0x80EE0001 and "src=digital" in raw:
        return _DIGITAL_HINT
    if code in _HINTS:
        return _HINTS[code]
    if _BUSY in raw:
        return _BUSY_HINT
    return (
        "unknown code — please open an issue at "
        f"{ISSUES_URL} with the title, firmware, and error"
    )


@dataclass(frozen=True)
class GateResult:
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    next_step: str | None = None


def _version(firmware: str) -> tuple[int, ...]:
    return tuple(int(part) for part in firmware.split("."))


def evaluate_gate(info: Inspection, *, console_fw: str, strict_fw: bool) -> GateResult:
    """An empty `console_fw` means unknown, so the firmware check is skipped."""
    blockers: list[str] = []
    warnings: list[str] = []
    if info.emulators:
        blockers.append(f"emulators present: {', '.join(info.emulators)}")
    if info.findings:
        blockers.append(f"findings: {', '.join(info.findings)}")
    next_step = _ANOTHER_PKG if blockers else None
    if info.kind != "pkg":
        blockers.append(f"not a PKG: kind={info.kind}")
    if info.ps4_kind:
        blockers.append("ps4 content not supported")
    if info.backport:
        warnings.append(f"backport applied: {', '.join(info.backport)}")
    if console_fw and info.firmware and _version(info.firmware) > _version(console_fw):
        reason = f"pkg built for firmware {info.firmware} > console {console_fw}"
        if strict_fw:
            blockers.append(reason)
            next_step = next_step or _NEWER_FIRMWARE
        else:
            warnings.append(f"{reason} ({_KEEP_FIRMWARE})")
    return GateResult(tuple(blockers), tuple(warnings), next_step)


def require_gate(gate: GateResult) -> None:
    """Reasons are PKG text, hence the repr: it keeps control bytes off the terminal."""
    if gate.blockers:
        reasons = "; ".join(gate.blockers)
        raise Ps5kitError(
            f"gate blocked: {reasons!r}", ExitCode.GATE, next_step=gate.next_step
        )


def _size(total_bytes: int | None) -> str:
    return "unknown size" if total_bytes is None else ui.format_size(total_bytes)


def summary(info: Inspection, gate: GateResult) -> str:
    return (
        f"{info.title_name or '(unknown)'} ({info.content_id}), "
        f"firmware {info.firmware or '?'}, {_size(info.total_bytes)}. "
        f"Blockers: {'; '.join(gate.blockers) or 'none'}. "
        f"Warnings: {'; '.join(gate.warnings) or 'none'}."
    )


@dataclass(frozen=True)
class InstallOptions:
    """`reinstall` has no effect until the Suite can report installed content ids."""

    force: bool = False
    reinstall: bool = False
    strict_fw: bool = False
    crc: Path | None = None
    keep_serving: bool = False
    timeout_mins: int | None = None
    verbose: bool = False


def _check_gate(
    info: Inspection, cfg: config.Config, opts: InstallOptions, job: Job
) -> None:
    gate = evaluate_gate(info, console_fw=cfg.firmware, strict_fw=opts.strict_fw)
    show = ui.trace if gate.blockers or gate.warnings else job.detail
    show(ui.safe(summary(info, gate)))
    if not opts.force:
        require_gate(gate)
    elif gate.blockers:
        ui.warn("--force: uploading despite the gate blockers")


def _warn_if_installed(suite: SuiteClient, title_id: str | None) -> None:
    """Best effort, and a warning only: the Suite reports title ids, not content ids."""
    try:
        games = suite.games()
        suite.apps()
    except Ps5kitError as err:
        ui.warn(ui.safe(f"installed-title lookup failed: {err}"))
        return
    for row in games.splitlines():
        fields = row.split("|")
        if fields[0] == title_id:
            version = fields[5] if len(fields) > 5 else "?"
            message = f"{title_id} already installed (version {version}); uploading"
            ui.warn(ui.safe(message))


def _stage(
    staging_dir: Path, pkg: Path, content_id: str, crc: Path | None
) -> dict[str, Path]:
    """A corrupt or encrypted sidecar member raises only once it is read."""
    try:
        crc = crc or sidecar.extract_crc(pkg, content_id)
        if crc is None:
            ui.warn("no CRC sidecar; proceeding without")
        return stage_pkg(staging_dir, pkg, content_id, crc)
    except _UNSTAGEABLE as err:
        raise Ps5kitError(f"cannot stage {str(pkg)!r}: {err!r}") from err


def _prepare(
    position: str,
    pkg: Path,
    staging_dir: Path,
    cfg: config.Config,
    opts: InstallOptions,
    *,
    job: Job,
    suite: SuiteClient,
    inspect: Callable[[Path], Inspection],
) -> tuple[Inspection, dict[str, Path]]:
    """Everything that can refuse a PKG before the console hears about it."""
    info = inspect(pkg)
    title = info.title_name or "(unknown)"
    ui.trace(ui.safe(f"{position}: {title} [{info.content_id}]"))
    _check_gate(info, cfg, opts, job)
    _warn_if_installed(suite, info.title_id)
    return info, _stage(staging_dir, pkg, info.content_id, opts.crc)


class _Stretch:
    """Seconds that something has lasted, poll after poll, without a break."""

    def __init__(self, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        self._since: float | None = None

    def secs(self, *, on: bool) -> float:
        now = self._monotonic()
        self._since = (now if self._since is None else self._since) if on else None
        return 0.0 if self._since is None else now - self._since


def _ended_unwatched(content_id: str, pct: int, unread_secs: float) -> bool:
    """A console that read it all is done, but one that stopped halfway may be paused."""
    if pct >= _WHOLE_PCT and unread_secs >= _SILENT_SECS:
        message = (
            f"could not confirm the end of the install of {content_id}: the console "
            f"read {pct}% of the PKG, but the Suite was not following; check it on the TV"
        )
        ui.warn(ui.safe(message))
        return True
    if unread_secs >= _PAUSE_SECS:
        message = (
            f"install of {content_id} did not finish: the Suite stopped following it "
            f"and the console stopped reading the PKG at {pct}%, "
            f"{_PAUSE_SECS / 60:.0f} min ago"
        )
        raise Ps5kitError(message, ExitCode.INSTALL_ERROR)
    return False


def _poll(
    suite: SuiteClient,
    content_id: str,
    stale: str | None,
    timeout: float,
    *,
    pkg_read: threading.Event,
    coverage: server.Coverage,
    job: Job,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> tuple[str | None, bool]:
    """Return the reply that ended this job, stale for the next, and if it confirms it.

    A Suite that lost an install never follows it again: from then on the reads tell how
    it goes, and any reply but its own DONE is about an install that someone else sent.
    """
    started = advanced = monotonic()
    unread, silent = _Stretch(monotonic), _Stretch(monotonic)
    progress: tuple[str | None, int | None] = (None, None)
    warned = False
    lost_with: str | None = None
    before_us = 0.0
    stage: str | None
    pct: int | None
    while monotonic() < started + timeout:
        pkg_read.clear()
        sleep(_POLL_SECS)
        status, outcome, answered = None, Outcome.PENDING, True
        try:
            status = suite.install_status()
        except Ps5kitError as err:
            ui.warn(ui.safe(f"poll failed, retrying: {err}"))
            answered = err.code != ExitCode.NETWORK
        else:
            outcome, stale = classify(status, content_id, stale)
        reading = pkg_read.is_set()
        unread_secs = unread.secs(on=not reading)
        silent_secs = silent.secs(on=not reading and not answered)
        if status and outcome is Outcome.UNWATCHED and lost_with is None:
            lost_with = status.raw
            message = (
                f"the Suite stopped following the install of {content_id} ({lost_with}); "
                "going on by what the console reads"
            )
            ui.warn(ui.safe(message))
        read_pct = min(int(before_us + coverage.pct()), 100)
        gone = silent_secs >= _SILENT_SECS
        unwatched = lost_with is not None and outcome is not Outcome.DONE
        if (gone or unwatched) and _ended_unwatched(content_id, read_pct, unread_secs):
            return lost_with, False
        if gone:
            message = (
                f"lost the console during the install of {content_id}: "
                f"no answer for {_SILENT_SECS / 60:.0f} min"
            )
            raise Ps5kitError(message, ExitCode.NETWORK, next_step="ps5kit status")
        if unwatched:
            outcome, stage, pct = Outcome.UNWATCHED, _TRANSFERRING, read_pct
            raw = f"the console has read {pct}% of the PKG"
        elif status:
            stage, pct, raw = status.stage, status.pct, status.raw
            if stage == _TRANSFERRING and pct is not None:
                before_us = max(before_us, pct - coverage.pct())
        else:
            continue
        if (stage, pct) != progress:
            progress = (stage, pct)
            advanced = monotonic()
            warned = False
        elif not warned and monotonic() - advanced >= _STALL_SECS:
            warned = True
            message = (
                f"install of {content_id} has not advanced for "
                f"{_STALL_SECS / 60:.0f} min; still waiting, press Ctrl+C to stop"
            )
            ui.warn(ui.safe(message))
        reply = ui.safe(f"[{monotonic() - started:.0f}s] {raw}")
        if stage is not None and pct is not None:
            job.detail(reply)
            job.draw(ui.safe(stage), pct)
        else:
            job.note(reply)
        if outcome is Outcome.DONE:
            return raw, True
        if outcome is Outcome.FAILED:
            job.error(ui.safe(raw))
            job.error(error_hint(raw))
            message = f"install of {content_id} failed"
            raise Ps5kitError(message, ExitCode.INSTALL_ERROR)
    message = f"install of {content_id} timed out after {timeout:.0f}s"
    raise Ps5kitError(message, ExitCode.TIMEOUT)


def _submit(suite: SuiteClient, cfg: config.Config, url: str, job: Job) -> None:
    job.detail(ui.safe(f"submitting {url}"))
    reply = suite.install(url)
    if reply == "STARTED":
        return
    request = build_url(config.require_host(cfg), "install", url)
    job.error(ui.safe(f"{request} replied {reply}"))
    if _HEX.search(reply) or _BUSY in reply:
        job.error(error_hint(reply))
    raise Ps5kitError("the Suite did not start the install", ExitCode.INSTALL_ERROR)


def _launch_command(info: Inspection) -> str | None:
    """Quoted because the title id is PKG text and the receipt invites a copy."""
    return f"ps5kit launch {shlex.quote(info.title_id)}" if info.title_id else None


def _hold(wait_for_interrupt: Callable[[], None], holding: threading.Event) -> None:
    """Ctrl-C is the normal way out here, so the chain's own exit code survives it."""
    holding.set()
    ui.trace("still serving; press Ctrl+C to stop")
    with contextlib.suppress(KeyboardInterrupt):
        wait_for_interrupt()


def install_chain(
    cfg: config.Config,
    pkgs: Sequence[Path],
    opts: InstallOptions,
    *,
    suite: SuiteClient,
    inspect: Callable[[Path], Inspection],
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    wait_for_interrupt: Callable[[], None],
) -> None:
    """Install `pkgs` in order, stopping at the first failure.

    A terminal reply left by an earlier job is ignored once, `DONE:` included.
    """
    if opts.crc is not None and len(pkgs) > 1:
        raise Ps5kitError("--crc applies only when installing a single PKG")
    for pkg in pkgs:
        check_readable(pkg)
    if opts.crc is not None:
        check_readable(opts.crc)
    host_ip = resolve_host_ip(cfg)
    names = [str(pkg) for pkg in pkgs]
    job = Job(
        "install",
        names,
        animations=cfg.animations,
        verbose=opts.verbose,
        celebrate=effects.fireworks,
        monotonic=monotonic,
        sleep=sleep,
    )
    suite.trace = job.detail
    drained = suite.install_status()
    job.detail(ui.safe(f"installstatus before the chain: {drained.raw}"))
    stale: str | None = drained.raw
    routes: dict[str, Path] = {}
    limit = math.inf if opts.timeout_mins is None else opts.timeout_mins * 60.0
    submitted = False
    holding = threading.Event()
    pkg_read = threading.Event()
    coverage: dict[str, server.Coverage] = {}

    def log_sent(path: str, start: int, stop: int) -> None:
        pkg_read.set()
        if path in coverage:
            coverage[path].add(start, stop)

    def log_access(message: str) -> None:
        """While `--keep-serving` holds, only these show that the console still reads."""
        (ui.trace if holding.is_set() else job.detail)(message)

    with tempfile.TemporaryDirectory(prefix="ps5kit-serve-") as staging:
        httpd = server.make_server(
            cfg.bind, cfg.port, routes.get, trace=log_access, sent=log_sent
        )
        with server.serving(httpd):
            warning = server.lan_warning(cfg.bind, net.lan_interfaces())
            if warning:
                ui.warn(ui.safe(warning))
            base = f"http://{host_ip}:{httpd.server_address[1]}"
            try:
                with job:
                    for position, pkg in enumerate(pkgs, 1):
                        job.start()
                        submitted = False
                        info, staged = _prepare(
                            f"PKG {position}/{len(pkgs)}",
                            pkg,
                            Path(staging),
                            cfg,
                            opts,
                            job=job,
                            suite=suite,
                            inspect=inspect,
                        )
                        cid = info.content_id
                        routes.pop(f"/{cid}.crc", None)
                        routes.update(staged)
                        size = pkg.stat().st_size
                        coverage[f"/{cid}.pkg"] = server.Coverage(size)
                        try:
                            _submit(suite, cfg, f"{base}/{cid}.pkg", job)
                            submitted = True
                            stale, confirmed = _poll(
                                suite,
                                cid,
                                stale,
                                limit,
                                pkg_read=pkg_read,
                                coverage=coverage[f"/{cid}.pkg"],
                                job=job,
                                sleep=sleep,
                                monotonic=monotonic,
                            )
                        except KeyboardInterrupt:
                            ui.warn(_MID_FLIGHT)
                            raise
                        job.done(
                            size=size,
                            next_command=_launch_command(info),
                            confirmed=confirmed,
                        )
            except Ps5kitError as err:
                reached = submitted or err.code == ExitCode.INSTALL_ERROR
                if opts.keep_serving and reached:
                    if not err.shown:
                        ui.error(ui.safe(str(err)))
                    _hold(wait_for_interrupt, holding)
                raise
            if opts.keep_serving:
                _hold(wait_for_interrupt, holding)
