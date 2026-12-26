"""`ps5kit install`: the flags of the install chain."""

import functools
from pathlib import Path
from typing import Annotated

import typer

from ps5kit import ExitCode, Ps5kitError, cli, forge, server, ui
from ps5kit import install as install_core
from ps5kit.cli.helptext import ASK_FIRST, command_help


@cli.app.command(
    "install",
    help=command_help(
        "Gate, serve and install each PKG in argv order.",
        console="installs the PKG",
        takes="minutes to hours",
        needs="the Suite up, ps5-dump-forge, this computer on until the end",
        ask_first=f"{ASK_FIRST} for --force.",
        examples=["ps5kit install Base.pkg Dlc.pkg"],
    ),
)
@cli.guard
def install_cmd(
    pkgs: Annotated[list[Path], typer.Argument(metavar="PKG...")],
    force: Annotated[
        bool, typer.Option("--force", help="Upload even if the gate blocks.")
    ] = False,
    reinstall: Annotated[
        bool, typer.Option("--reinstall", help="No effect in v0.1.")
    ] = False,
    strict_fw: Annotated[
        bool, typer.Option("--strict-fw", help="Block a PKG built for newer firmware.")
    ] = False,
    crc: Annotated[
        Path | None, typer.Option("--crc", help="CRC sidecar; single PKG only.")
    ] = None,
    keep_serving: Annotated[
        bool, typer.Option("--keep-serving", help="Keep serving until Ctrl-C.")
    ] = False,
    timeout_mins: Annotated[
        int | None,
        typer.Option("--timeout-mins", help="Per-PKG limit; none by default."),
    ] = None,
    verbose: cli.VerboseOpt = False,
    host: cli.HostOpt = None,
    save: cli.SaveOpt = False,
    host_ip: cli.HostIpOpt = None,
    port: cli.PortOpt = None,
) -> None:
    if timeout_mins is not None and timeout_mins <= 0:
        raise Ps5kitError("--timeout-mins must be positive", ExitCode.CONFIG)
    cfg = cli.load_config(host, save, host_ip, port)
    opts = install_core.InstallOptions(
        force=force,
        reinstall=reinstall,
        strict_fw=strict_fw,
        crc=crc,
        keep_serving=keep_serving,
        timeout_mins=timeout_mins,
        verbose=verbose,
    )
    binary = cfg.dump_forge or "ps5-dump-forge"
    install_core.install_chain(
        cfg,
        pkgs,
        opts,
        suite=cli.make_suite(cfg),
        inspect=functools.partial(
            forge.inspect_pkg, binary, trace=ui.detail_sink(verbose)
        ),
        wait_for_interrupt=server.wait_for_interrupt,
    )
