from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Annotated

import typer

from ps5kit import ExitCode, Ps5kitError, cli, config, net, ui
from ps5kit.cli.helptext import command_help
from ps5kit.suite import InstallStatus, SuiteClient


def collect_status(
    host: str, *, suite: SuiteClient, timeout: float = 2.0
) -> dict[str, object]:
    """A Suite failure is reported in `info` instead of raised so every probe shows."""

    def read_suite() -> tuple[bool, str, InstallStatus | None]:
        """One request at a time, and no second one to a Suite that is down."""
        try:
            body = suite.info()
        except Ps5kitError as err:
            return False, str(err), None
        suite.trace(ui.safe(f"suite info: {body}"))
        try:
            return True, body, suite.install_status()
        except Ps5kitError:
            return True, body, None

    with ThreadPoolExecutor(max_workers=5) as pool:
        ddp = pool.submit(net.ddp_probe, host, timeout=timeout)
        ping = pool.submit(net.ping, host, timeout=timeout)
        elfldr = pool.submit(net.tcp_open, host, 9021, timeout=timeout)
        socket_9113 = pool.submit(net.tcp_open, host, 9113, timeout=timeout)
        answers = pool.submit(read_suite)
    reply = ddp.result()
    suite_http, body, install = answers.result()
    return {
        "host": host,
        "ddp": reply.status_line if reply else None,
        "firmware": reply.firmware if reply else None,
        "ping": ping.result(),
        "elfldr_9021": elfldr.result(),
        "suite_9113": socket_9113.result(),
        "suite_http": suite_http,
        "info": body,
        "install": asdict(install) if install else None,
    }


def next_step(report: Mapping[str, object]) -> str | None:
    if report["suite_http"]:
        if report["ping"]:
            return None
        return "the Suite is up; this computer cannot ping the console"
    if report["elfldr_9021"]:
        return (
            "if an install is running, let it end; otherwise close any open game and "
            "run ps5kit bootstrap (it can crash the console)"
        )
    awake = " 200" in str(report["ddp"])
    if report["ping"] or report["suite_9113"] or awake:
        return "run elnino on the PS5, then ps5kit bootstrap"
    return "check that the console is on and that ps5.host is its address"


def _cell(value: object) -> str:
    """The install arrives as a dict; every other value is a scalar."""
    if value is None:
        return "-"
    if not isinstance(value, dict):
        return str(value)
    match value["state"]:
        case "progress":
            return f"{value['stage']} {value['pct']}%"
        case "done":
            return f"done {value['content_id']}"
        case "idle":
            return "idle"
    return str(value["raw"])


@cli.app.command(
    "status",
    help=command_help(
        "Probe the console and print its state.",
        console="reads only; also shows the current install",
        takes="a few seconds",
        examples=["ps5kit status --json"],
        details=(
            "While the Suite is down, install is null (- in the table). That means "
            "unknown: an install can still be running."
        ),
    ),
)
@cli.guard
def status_cmd(
    host: cli.HostOpt = None,
    save: cli.SaveOpt = False,
    host_ip: cli.HostIpOpt = None,
    port: cli.PortOpt = None,
    as_json: Annotated[bool, typer.Option("--json", help="JSON output.")] = False,
    timeout: Annotated[
        float, typer.Option(min=0.1, help="Seconds per network probe.")
    ] = 2.0,
    verbose: cli.VerboseOpt = False,
) -> None:
    cfg = cli.load_config(host, save, host_ip, port)
    target = config.require_host(cfg)
    suite = cli.make_suite(cfg)
    suite.trace = ui.detail_sink(verbose)
    report = collect_status(target, suite=suite, timeout=timeout)
    if as_json:
        ui.emit_json(report)
    else:
        rows = [(key, ui.safe(_cell(value))) for key, value in report.items()]
        ui.emit_table("PS5 status", rows)
    if step := next_step(report):
        cli.echo_next(step)
    if not (report["ping"] and report["suite_http"]):
        raise typer.Exit(ExitCode.NETWORK)
