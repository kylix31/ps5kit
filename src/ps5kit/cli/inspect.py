"""`ps5kit inspect`: PKG metadata and the install gate, without a console."""

from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer

from ps5kit import cli, config, forge, ui
from ps5kit import install as install_core
from ps5kit.cli.helptext import command_help


@cli.app.command(
    "inspect",
    help=command_help(
        "Read PKG with ps5-dump-forge and apply the install gate.",
        details=(
            "The gate blocks a PKG with emulator files or findings, anything that is "
            "not a PS5 PKG and, with --strict-fw, a PKG built for newer firmware. The "
            "way out is another PKG, or a rebuild with ps5kit convert from a folder "
            "dump without those files."
        ),
        console="not used",
        takes="usually seconds",
        needs="ps5-dump-forge",
        examples=["ps5kit inspect MyGame.pkg"],
    ),
)
@cli.guard
def inspect_cmd(
    pkg: Path,
    as_json: Annotated[bool, typer.Option("--json", help="JSON output.")] = False,
    strict_fw: Annotated[
        bool, typer.Option("--strict-fw", help="Block a PKG built for newer firmware.")
    ] = False,
    verbose: cli.VerboseOpt = False,
) -> None:
    cfg = config.load()
    install_core.check_readable(pkg)
    binary = cfg.dump_forge or "ps5-dump-forge"
    info = forge.inspect_pkg(binary, pkg, trace=ui.detail_sink(verbose))
    gate = install_core.evaluate_gate(
        info, console_fw=cfg.firmware, strict_fw=strict_fw
    )
    if as_json:
        verdict = {"blockers": gate.blockers, "warnings": gate.warnings}
        ui.emit_json(asdict(info) | verdict)
    else:
        ui.out(ui.safe(install_core.summary(info, gate)))
    install_core.require_gate(gate)
