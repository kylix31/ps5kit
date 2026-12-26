import contextlib
import signal
from collections.abc import Iterator
from types import FrameType


def _interrupt(_signum: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


@contextlib.contextmanager
def hangup_as_interrupt() -> Iterator[None]:
    """Hangup and kill then unwind like Ctrl+C, so cleanup runs; ignored ones stay."""
    previous = {
        signum: signal.signal(signum, _interrupt)
        for signum in (signal.SIGHUP, signal.SIGTERM)
        if signal.getsignal(signum) != signal.SIG_IGN
    }
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
