from enum import IntEnum

__version__ = "0.1.0"


class ExitCode(IntEnum):
    """Scripting contract: callers branch on these values, so never renumber them."""

    OK = 0
    GENERIC = 1
    GATE = 10
    INSTALL_ERROR = 11
    NETWORK = 12
    TIMEOUT = 13
    PORT_IN_USE = 14
    PANIC = 15
    CONFIG = 20
    PAYLOAD_MISSING = 21
    PKG_UNREADABLE = 22
    FORGE = 30
    SIGINT = 130


EXIT_MEANINGS = {
    ExitCode.OK: "it worked; read any warning on stderr",
    ExitCode.GENERIC: "any other failure; the message explains it",
    ExitCode.GATE: "the install gate blocked the PKG",
    ExitCode.INSTALL_ERROR: "the install was refused, failed or stalled",
    ExitCode.NETWORK: "the console or the Suite does not answer",
    ExitCode.TIMEOUT: "--timeout-mins ran out",
    ExitCode.PORT_IN_USE: "another program uses the server port",
    ExitCode.PANIC: "port 9021 stayed closed, or the console dropped",
    ExitCode.CONFIG: "a setting is missing or invalid",
    ExitCode.PAYLOAD_MISSING: "a payload file is missing",
    ExitCode.PKG_UNREADABLE: "the PKG file cannot be read",
    ExitCode.FORGE: "ps5-dump-forge is missing or failed",
    ExitCode.SIGINT: "stopped with Ctrl+C",
}


class Ps5kitError(Exception):
    """An expected failure that carries the process exit code to report.

    `shown` marks a message already on screen, so the CLI does not print it twice.
    `next_step` stays out of the message, which other output quotes.
    """

    shown = False

    def __init__(
        self,
        message: str,
        code: ExitCode = ExitCode.GENERIC,
        *,
        next_step: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.next_step = next_step
