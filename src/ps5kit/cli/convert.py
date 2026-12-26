"""`ps5kit convert`: rebuild a PKG folder dump into a PKG, without a console."""

import shlex
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from ps5kit import cli, config, effects, forge, ui
from ps5kit.cli.helptext import command_help
from ps5kit.job import Job


class Kraken(StrEnum):
    FAST = "fast"
    BALANCED = "balanced"
    SMALLEST = "smallest"
    STORED = "stored"


@cli.app.command(
    "convert",
    help=command_help(
        "Rebuild a PKG folder dump into a PKG with ps5-dump-forge.",
        console="not used",
        takes="minutes to hours",
        needs="ps5-dump-forge, free space for a PKG about as big as the folder",
        examples=["ps5kit convert MyGame-folder -o MyGame.pkg"],
    ),
)
@cli.guard
def convert_cmd(
    folder: Path,
    out: Annotated[Path, typer.Option("--out", "-o", help="PKG to write.")],
    kraken: Annotated[Kraken, typer.Option(help="Compression preset.")] = Kraken.FAST,
    threads: Annotated[
        int | None,
        typer.Option(min=1, help="Compression threads; default: all cores."),
    ] = None,
) -> None:
    cfg = config.load()
    with Job(
        "convert",
        [str(out)],
        animations=cfg.animations,
        celebrate=effects.fireworks,
    ) as job:
        job.start()

        def on_progress(stage: str, done: int, total: int) -> None:
            job.draw(ui.safe(stage), done * 100 // total if total > 0 else 0)

        forge.convert(
            cfg.dump_forge or "ps5-dump-forge",
            folder,
            out,
            kraken=kraken.value,
            threads=threads,
            on_progress=on_progress,
            trace=ui.trace,
            relay_stderr=job.covers_stderr,
        )
        job.done(
            size=out.stat().st_size if out.is_file() else None,
            next_command=f"ps5kit install {shlex.quote(str(out))}",
        )
