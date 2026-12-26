from pathlib import Path
from typing import Annotated

import typer

from ps5kit import cli, elfldr
from ps5kit.cli.helptext import ASK_FIRST, command_help
from ps5kit.steps import Steps


@cli.app.command(
    "bootstrap",
    help=command_help(
        "Send the Suite and kstuff payloads to the console.",
        console="loads the Suite and kstuff; can cause a kernel panic",
        takes="30 seconds to 3 minutes",
        needs="elnino run since the last boot, no game open, both payload files",
        ask_first=f"{ASK_FIRST}.",
        examples=["ps5kit bootstrap"],
    ),
)
@cli.guard
def bootstrap_cmd(
    host: cli.HostOpt = None,
    save: cli.SaveOpt = False,
    host_ip: cli.HostIpOpt = None,
    port: cli.PortOpt = None,
    suite: Annotated[
        Path | None, typer.Option(help="Overrides payloads.suite_elf.")
    ] = None,
    kstuff: Annotated[
        Path | None, typer.Option(help="Overrides payloads.kstuff_elf.")
    ] = None,
    wait_elfldr_secs: Annotated[
        int, typer.Option(min=0, help="Seconds to wait for port 9021.")
    ] = 120,
    verbose: cli.VerboseOpt = False,
) -> None:
    cfg = cli.load_config(host, save, host_ip, port, suite=suite, kstuff=kstuff)
    with Steps(animations=cfg.animations, verbose=verbose) as steps:
        elfldr.bootstrap(
            cfg, wait_elfldr_secs=wait_elfldr_secs, trace=steps.note, step=steps.step
        )
