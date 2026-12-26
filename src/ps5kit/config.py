import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import tomli_w

from ps5kit import ExitCode, Ps5kitError

KEYS = (
    "ps5.host",
    "ps5.firmware",
    "payloads.suite_elf",
    "payloads.kstuff_elf",
    "server.port",
    "server.bind",
    "server.host_ip",
    "recover.dns",
    "tools.dump_forge",
    "ui.animations",
)

_HOST = re.compile(r"[A-Za-z0-9_.:][A-Za-z0-9_.:-]*")
_FIRMWARE = re.compile(r"\d+\.\d+")
_SWITCH = {"true": True, "false": False}


def cache_dir() -> Path:
    return Path.home() / ".cache" / "ps5kit"


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "ps5kit" / "config.toml"


@dataclass(frozen=True)
class Config:
    host: str | None = None
    firmware: str = "14.20"
    suite_elf: Path = field(
        default_factory=lambda: cache_dir() / "payloads" / "ps5_suite_server.elf"
    )
    kstuff_elf: Path = field(
        default_factory=lambda: cache_dir() / "payloads" / "kstuff.elf"
    )
    port: int = 18995
    bind: str = "0.0.0.0"
    host_ip: str = ""
    dns: str = ""
    dump_forge: str = "ps5-dump-forge"
    animations: bool = True


def require_key(key: str) -> None:
    if key not in KEYS:
        raise Ps5kitError(f"unknown config key: {key}", ExitCode.CONFIG)


def _is_host(value: str) -> bool:
    """Names IDNA cannot encode make sockets raise UnicodeError instead of OSError."""
    try:
        value.encode("idna")
    except UnicodeError:
        return False
    return _HOST.fullmatch(value) is not None


def _parse(key: str, value: object) -> Any:
    """The host is allowlisted because it ends up in URLs and command arguments."""
    name = key.partition(".")[2]
    if name == "host_ip" and value != "":
        try:
            ipaddress.IPv4Address(str(value))
        except ValueError as err:
            message = "host_ip must be an IPv4 literal or empty"
            raise Ps5kitError(message, ExitCode.CONFIG) from err
    if (
        name == "firmware"
        and value != ""
        and not (isinstance(value, str) and _FIRMWARE.fullmatch(value))
    ):
        message = "firmware must be MAJOR.MINOR like 14.20 or empty"
        raise Ps5kitError(message, ExitCode.CONFIG)
    if name == "port":
        valid = type(value) is int and 1 <= value <= 65535
    elif name == "animations":
        valid = isinstance(value, bool)
    elif name == "host":
        valid = isinstance(value, str) and _is_host(value)
    elif name.endswith("_elf"):
        valid = isinstance(value, str | Path) and str(value) != ""
    else:
        valid = isinstance(value, str | Path)
    if not valid:
        raise Ps5kitError(f"invalid value for {key}: {value!r}", ExitCode.CONFIG)
    if name == "dump_forge":
        return os.path.expanduser(str(value))
    return Path(os.path.expanduser(str(value))) if name.endswith("_elf") else value


def _read(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as err:
        raise Ps5kitError(f"cannot read {path}: {err}", ExitCode.CONFIG) from err
    for key in KEYS:
        section = key.partition(".")[0]
        if not isinstance(data.get(section, {}), dict):
            raise Ps5kitError(f"[{section}] in {path} is not a table", ExitCode.CONFIG)
    return data


def load(path: Path | None = None) -> Config:
    data = _read(path or config_path())
    values: dict[str, Any] = {}
    for key in KEYS:
        section, _, name = key.partition(".")
        raw = data.get(section, {}).get(name)
        if raw is None or (name == "host" and raw == ""):
            continue
        values[name] = _parse(key, raw)
    return Config(**values)


def with_overrides(
    cfg: Config,
    *,
    host: str | None = None,
    host_ip: str | None = None,
    port: int | None = None,
    suite: Path | None = None,
    kstuff: Path | None = None,
) -> Config:
    flags = {
        "ps5.host": host,
        "server.host_ip": host_ip,
        "server.port": port,
        "payloads.suite_elf": suite,
        "payloads.kstuff_elf": kstuff,
    }
    changes = {
        key.partition(".")[2]: _parse(key, value)
        for key, value in flags.items()
        if value is not None
    }
    return replace(cfg, **changes)


def require_host(cfg: Config) -> str:
    if cfg.host is None:
        raise Ps5kitError(
            "ps5 host not set",
            ExitCode.CONFIG,
            next_step="ps5kit config set ps5.host <ip>, or pass --host <ip>",
        )
    return cfg.host


def set_value(key: str, value: str, path: Path | None = None) -> None:
    """Resolves symlinks first so a dotfile-managed config is not replaced by a copy."""
    require_key(key)
    section, _, name = key.partition(".")
    typed: object = value
    if name == "port" and value.isdecimal():
        typed = int(value)
    elif name == "animations":
        typed = _SWITCH.get(value, value)
    _parse(key, typed)
    target = (path or config_path()).resolve()
    data = _read(target)
    updated = {**data, section: {**data.get(section, {}), name: typed}}
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".toml.new")
    with temp.open("wb") as handle:
        tomli_w.dump(updated, handle)
    if target.exists():
        os.chmod(temp, target.stat().st_mode & 0o7777)
    os.replace(temp, target)


def as_dict(cfg: Config) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for key in KEYS:
        section, _, name = key.partition(".")
        value = getattr(cfg, name)
        plain = str(value) if isinstance(value, Path) else value
        result.setdefault(section, {})[name] = plain
    return result
