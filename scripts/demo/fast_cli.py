"""Usage: fast_cli.py SPEED ARGS... runs the real CLI on a clock SPEED times faster.

The clock changes before ps5kit is imported, because its signatures capture it.
"""

import functools
import sys
import time


def main() -> None:
    """The user's own config may name a real console, so only loopback is accepted.

    The fireworks keep the real clock: they give up when a frame takes too long.
    """
    speed = float(sys.argv[1])
    monotonic, sleep = time.monotonic, time.sleep
    time.monotonic = lambda: monotonic() * speed
    time.sleep = lambda seconds: sleep(seconds / speed)

    from ps5kit import cli, config, effects

    if config.load().host != "127.0.0.1":
        sys.exit("the demo runs only with ps5.host = 127.0.0.1: use record.py")
    effects.fireworks = functools.partial(
        effects.fireworks, monotonic=monotonic, sleep=sleep
    )
    sys.argv = ["ps5kit", *sys.argv[2:]]
    cli.main()


if __name__ == "__main__":
    main()
