"""`ps5kit serve`: the range server alone, without the Suite."""

import re
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from ps5kit import cli, net, server, sidecar, ui
from ps5kit import install as install_core
from ps5kit.cli.helptext import command_help

_wait = server.wait_for_interrupt


def _stem_content_id(stem: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "_", stem)[:64]


@cli.app.command(
    "serve",
    help=command_help(
        "Serve PKG to the PS5 over HTTP until Ctrl-C.",
        console="reads the PKG when something asks it to",
        takes="until Ctrl+C",
        examples=["ps5kit serve MyGame.pkg"],
    ),
)
@cli.guard
def serve_cmd(
    pkg: Path,
    crc: Annotated[
        Path | None, typer.Option(help="CRC sidecar; default: the PKG's zip tail.")
    ] = None,
    host: cli.HostOpt = None,
    save: cli.SaveOpt = False,
    host_ip: cli.HostIpOpt = None,
    port: cli.PortOpt = None,
) -> None:
    cfg = cli.load_config(host, save, host_ip, port)
    install_core.check_readable(pkg)
    if crc is not None:
        install_core.check_readable(crc)
    address = install_core.resolve_host_ip(cfg)
    member = sidecar.find_crc_member(pkg)
    if member is None:
        content_id = _stem_content_id(pkg.stem)
        ui.warn("no zip-tail sidecar; using sanitized stem as content-id")
    else:
        content_id = member[0]
        crc = crc or sidecar.extract_crc(pkg, content_id)
    with tempfile.TemporaryDirectory(prefix="ps5kit-serve-") as staging:
        routes = install_core.stage_pkg(Path(staging), pkg, content_id, crc)
        httpd = server.make_server(cfg.bind, cfg.port, routes.get, trace=ui.trace)
        warning = server.lan_warning(cfg.bind, net.lan_interfaces())
        if warning:
            ui.warn(ui.safe(warning))
        with server.serving(httpd):
            for route in routes:
                ui.trace(ui.safe(f"http://{address}:{cfg.port}{route}"))
            _wait()
