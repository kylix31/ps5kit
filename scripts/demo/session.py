"""What the demo shows: the real CLI at a typed prompt, against the fake console."""

import subprocess
import sys
import time
from pathlib import Path

import fake_console

FAST_CLI = Path(__file__).with_name("fast_cli.py")


def say(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def run(speed: int, line: str) -> None:
    say("\x1b[1;36m$\x1b[0m ")
    for char in line:
        say(char)
        time.sleep(0.045)
    time.sleep(0.35)
    say("\r\n")
    arguments = line.split()[1:]
    command = [sys.executable, str(FAST_CLI), str(speed), *arguments]
    done = subprocess.run(command, check=False)
    if done.returncode:
        sys.exit(done.returncode)


def main() -> None:
    fake_console.serve()
    time.sleep(0.4)
    run(10, "ps5kit bootstrap")
    time.sleep(0.9)
    say("\r\n")
    run(40, "ps5kit install MyGame.pkg")
    time.sleep(3.5)


if __name__ == "__main__":
    main()
