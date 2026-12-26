"""Post-panic reconnect: wait for the console, then say what to do on it."""

import contextlib
import time
from collections.abc import Callable

from ps5kit import config, net, ui
from ps5kit.steps import Step


def recover(
    cfg: config.Config,
    *,
    rebootstrap: bool,
    bootstrap: Callable[[], None],
    ping: Callable[[str], bool] = net.ping,
    sleep: Callable[[float], None] = time.sleep,
    trace: Callable[[str], None] = ui.trace,
    step: Step = contextlib.nullcontext,
) -> None:
    """Never reads stdin, so it also completes when run unattended."""
    host = config.require_host(cfg)
    count = 0
    with step("console answers ping"):
        while not ping(host):
            sleep(2)
            count += 1
            trace(ui.safe(f"waiting for ping ({count})"))
    if cfg.dns:
        ui.trace(f"Set the console DNS to {ui.safe(cfg.dns)} in the Network settings")
    else:
        ui.trace(
            "Point the console DNS at your kstuff elnino host via the Network settings"
        )
    ui.trace("Open the User's Guide in the PS5 browser")
    if rebootstrap:
        bootstrap()
