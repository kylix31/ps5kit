import contextlib
import functools
import json
import shutil
import sys
import traceback
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Annotated, ParamSpec, TypeVar

import typer

from ps5kit import EXIT_MEANINGS, ExitCode, Ps5kitError, config, effects, ui
from ps5kit.cli.helptext import ASK_FIRST, command_help
from ps5kit.suite import SuiteClient

P = ParamSpec("P")
R = TypeVar("R")

HostOpt = Annotated[
    str | None, typer.Option("--host", help="PS5 address; overrides ps5.host.")
]
SaveOpt = Annotated[
    bool, typer.Option("--save", help="Persist --host to config.toml before running.")
]
HostIpOpt = Annotated[
    str | None, typer.Option("--host-ip", help="Overrides server.host_ip.")
]
PortOpt = Annotated[int | None, typer.Option("--port", help="Overrides server.port.")]
VerboseOpt = Annotated[
    bool, typer.Option("--verbose", help="Show the technical lines too.")
]

app: typer.Typer = typer.Typer(
    no_args_is_help=True,
    help=(
        "Command-line automation for the post-jailbreak PS5 workflow.\n\n"
        "AI agents: run ps5kit --skill first.\n\n"
        "Usual order: status, bootstrap, inspect, install, launch. Commands that talk "
        "to the console need the ps5.host setting or --host."
    ),
    epilog="\n".join(
        ["Exit codes:", *(f"{c.value} {c.name}: {EXIT_MEANINGS[c]}" for c in ExitCode)]
    ),
)
config_app = typer.Typer(no_args_is_help=True, help="Read and write config.toml.")
cache_app = typer.Typer(no_args_is_help=True, help="Manage the local cache.")
app.add_typer(config_app, name="config")
app.add_typer(cache_app, name="cache")


def _print_skill(wanted: bool) -> None:
    if wanted:
        skill = resources.files("ps5kit").joinpath("SKILL.md")
        typer.echo(skill.read_text(encoding="ascii"), nl=False)
        raise typer.Exit


@app.callback()
def root(
    skill: Annotated[
        bool,
        typer.Option(
            "--skill",
            is_eager=True,
            callback=_print_skill,
            help="Print the agent skill, a SKILL.md, and exit.",
        ),
    ] = False,
) -> None:
    """Eager, so the skill prints before anything can read a broken config."""


def main() -> None:
    """A broken config only costs the splash: the help has to print anyway."""
    if len(sys.argv) == 1:
        with contextlib.suppress(Ps5kitError):
            effects.splash(animations=config.load().animations)
    app()


def echo_next(step: str) -> None:
    typer.echo(f"next: {step}", err=True)


def guard(fn: Callable[P, R]) -> Callable[P, R]:
    """Typer's control-flow signals subclass Exception and must keep their own codes."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except (typer.Exit, typer.Abort, typer.BadParameter):
            raise
        except Ps5kitError as err:
            if not err.shown:
                typer.echo(str(err), err=True)
            if err.next_step is not None:
                echo_next(err.next_step)
            sys.exit(err.code)
        except KeyboardInterrupt:
            sys.exit(ExitCode.SIGINT)
        except Exception as err:
            traceback.print_exc()
            raise SystemExit(ExitCode.GENERIC) from err

    return wrapper


def load_config(
    host: str | None,
    save: bool,
    host_ip: str | None,
    port: int | None,
    *,
    suite: Path | None = None,
    kstuff: Path | None = None,
) -> config.Config:
    cfg = config.with_overrides(
        config.load(),
        host=host,
        host_ip=host_ip,
        port=port,
        suite=suite,
        kstuff=kstuff,
    )
    if save:
        if host is None:
            raise Ps5kitError("--save needs --host <ip>", ExitCode.CONFIG)
        config.set_value("ps5.host", host)
    return cfg


def make_suite(cfg: config.Config) -> SuiteClient:
    """Test seam: siblings call it as `cli.make_suite` so a patch reaches them."""
    return SuiteClient(config.require_host(cfg))


@config_app.command(
    "set",
    help=command_help(
        "Write KEY (section.name) to config.toml.",
        console="not used",
        takes="instant",
        examples=["ps5kit config set ps5.host 192.168.0.50"],
    ),
)
@guard
def config_set(key: str, value: str) -> None:
    config.set_value(key, value)


def _plain(value: object) -> str:
    """Prints booleans the way `config set` and TOML spell them."""
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


@config_app.command(
    "get",
    help=command_help(
        "Print the effective value of KEY, or of every key.",
        console="not used",
        takes="instant",
        examples=["ps5kit config get ps5.host"],
    ),
)
@guard
def config_get(
    key: Annotated[str | None, typer.Argument()] = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON output.")] = False,
) -> None:
    if key is not None:
        config.require_key(key)
    values = config.as_dict(config.load())
    flat = {
        f"{section}.{name}": value
        for section, table in values.items()
        for name, value in table.items()
    }
    if as_json:
        typer.echo(json.dumps(values if key is None else flat[key], indent=2))
    elif key is None:
        for name, value in flat.items():
            typer.echo(f"{name} = {_plain(value)}")
    else:
        typer.echo(_plain(flat[key]))


@cache_app.command(
    "clear",
    help=command_help(
        "Delete cached CRC sidecars.",
        console="not used",
        takes="instant",
        ask_first=f"{ASK_FIRST} for --payloads.",
        examples=["ps5kit cache clear"],
    ),
)
@guard
def cache_clear(
    payloads: Annotated[
        bool, typer.Option("--payloads", help="Also delete the payload ELFs.")
    ] = False,
) -> None:
    for name in ["crc", "payloads"] if payloads else ["crc"]:
        directory = config.cache_dir() / name
        if directory.exists():
            shutil.rmtree(directory)


@app.command(
    help=command_help(
        "Launch an installed title by its title ID.",
        console="opens the title; can close the game that is open",
        takes="seconds",
        needs=(
            "the Suite up; the title ID is the PPSA00000 part of the content ID "
            "UP0000-PPSA00000_00-..."
        ),
        ask_first=f"{ASK_FIRST}.",
        examples=["ps5kit launch PPSA00000"],
    )
)
@guard
def launch(
    title_id: str,
    host: HostOpt = None,
    save: SaveOpt = False,
    host_ip: HostIpOpt = None,
    port: PortOpt = None,
    verbose: VerboseOpt = False,
) -> None:
    client = make_suite(load_config(host, save, host_ip, port))
    client.trace = ui.detail_sink(verbose)
    typer.echo(client.launch_game(title_id))


@app.command(
    help=command_help(
        "Run a shell command on the console through the Suite API.",
        console=(
            "sends the command to the Suite, which usually answers Shell not active"
        ),
        takes="seconds",
        needs="the Suite up",
        ask_first=f"{ASK_FIRST}.",
        examples=['ps5kit shell "ls /data"'],
    )
)
@guard
def shell(
    cmd: str,
    host: HostOpt = None,
    save: SaveOpt = False,
    host_ip: HostIpOpt = None,
    port: PortOpt = None,
    verbose: VerboseOpt = False,
) -> None:
    client = make_suite(load_config(host, save, host_ip, port))
    client.trace = ui.detail_sink(verbose)
    sys.stdout.write(client.shell(cmd))


from ps5kit.cli import bootstrap as _bootstrap  # noqa: F401
from ps5kit.cli import convert as _convert  # noqa: F401
from ps5kit.cli import inspect as _inspect  # noqa: F401
from ps5kit.cli import install as _install  # noqa: F401
from ps5kit.cli import recover as _recover  # noqa: F401
from ps5kit.cli import serve as _serve  # noqa: F401
from ps5kit.cli import status as _status  # noqa: F401
