"""`ps5kit recover`: reconnect after a panic, optionally re-running bootstrap."""

from typing import Annotated

import typer

from ps5kit import cli, config, elfldr
from ps5kit import recover as recover_core
from ps5kit.cli.helptext import ASK_FIRST, command_help
from ps5kit.steps import Steps


@cli.app.command(
    "recover",
    help=command_help(
        "Wait for the console and print the reconnect steps.",
        console="waits for ping; --rebootstrap also runs bootstrap",
        takes="until the console answers, without a limit",
        needs="the ping program on this computer",
        ask_first=f"{ASK_FIRST} for --rebootstrap.",
        examples=["ps5kit recover"],
    ),
)
@cli.guard
def recover_cmd(
    rebootstrap: Annotated[
        bool, typer.Option("--rebootstrap", help="Run bootstrap once ping answers.")
    ] = False,
    host: cli.HostOpt = None,
    save: cli.SaveOpt = False,
    host_ip: cli.HostIpOpt = None,
    port: cli.PortOpt = None,
    verbose: cli.VerboseOpt = False,
) -> None:
    cfg = cli.load_config(host, save, host_ip, port)
    config.require_host(cfg)
    with Steps(animations=cfg.animations, verbose=verbose) as steps:
        recover_core.recover(
            cfg,
            rebootstrap=rebootstrap,
            bootstrap=lambda: elfldr.bootstrap(cfg, trace=steps.note, step=steps.step),
            trace=steps.note,
            step=steps.step,
        )
