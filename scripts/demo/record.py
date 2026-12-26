"""Records docs/assets/demo.svg: the real CLI against a console faked on loopback.

Needs `asciinema` and `svg-term-cli`. Run it with `uv run python scripts/demo/record.py`.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import tomli_w

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TOOLS = ("asciinema", "svg-term")
GAME_SIZE = 42 * 1024**3
BACKGROUND = "#0d1117"
PRIVATE = re.compile(r"/home/|/tmp/|\b\d{1,3}(\.\d{1,3}){3}\b")
HALFWAY = re.compile(r" 5\d%\r\n")


def isolated_environment(work: Path) -> dict[str, str]:
    """The user's own config may name a real console, and the session runs `bootstrap`."""
    return {
        "PATH": f"{work / 'bin'}:{os.environ['PATH']}",
        "LANG": "C.UTF-8",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "SHELL": "/bin/sh",
        "HOME": str(work),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
    }


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port: int = probe.getsockname()[1]
        return port


def prepare(work: Path) -> None:
    """The PKG is sparse, and ends in the fixture's zip tail so that it has a sidecar."""
    payloads = {f"{name}_elf": work / f"{name}.elf" for name in ("suite", "kstuff")}
    for payload in payloads.values():
        payload.write_bytes(b"elf")
    config = work / "config" / "ps5kit" / "config.toml"
    config.parent.mkdir(parents=True)
    loopback = "127.0.0.1"
    settings = {
        "ps5": {"host": loopback},
        "server": {"host_ip": loopback, "bind": loopback, "port": free_port()},
        "payloads": {key: str(path) for key, path in payloads.items()},
    }
    config.write_text(tomli_w.dumps(settings), encoding="utf-8")
    with (work / "MyGame.pkg").open("wb") as pkg:
        pkg.truncate(GAME_SIZE)
        pkg.seek(GAME_SIZE)
        pkg.write((FIXTURES / "tiny.pkg.zip").read_bytes())
    clean = json.loads((FIXTURES / "inspect_clean.json").read_text(encoding="utf-8"))
    info = {**clean, "title_name": "My Game", "total_bytes": GAME_SIZE}
    forge = work / "bin" / "ps5-dump-forge"
    forge.parent.mkdir()
    forge.write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(json.dumps(info))}\n")
    forge.chmod(0o755)


def run(command: list[str], work: Path) -> None:
    env = isolated_environment(work)
    done = subprocess.run(command, cwd=work, env=env, check=False)
    if done.returncode:
        sys.exit(f"{command[0]} failed (exit {done.returncode})")


def halfway(cast: str) -> float:
    for line in cast.splitlines()[1:]:
        at, _, text = json.loads(line)
        if HALFWAY.search(text):
            return float(at)
    sys.exit("the recording is incomplete: the ship never got halfway")


def finish(svg: str, still_at: float) -> str:
    """svg-term exits 0 when it ignores the theme, and it knows nothing of reduced motion."""
    if BACKGROUND not in svg:
        sys.exit("svg-term ignored the theme")
    if "INSTALLED" not in svg:
        sys.exit("the recording is incomplete: it has no receipt")
    if PRIVATE.search(svg):
        sys.exit("the recording shows a private path or address")
    still = (
        "@media (prefers-reduced-motion:reduce){g[style*='animation']"
        "{animation-play-state:paused!important;"
        f"animation-delay:-{still_at:.1f}s!important}}}}"
    )
    return svg.replace("<style>", f"<style>{still}", 1)


def record(work: Path) -> str:
    prepare(work)
    cast, svg = work / "demo.cast", work / "demo.svg"
    session = shlex.join([sys.executable, str(HERE / "session.py")])
    options = ["-q", "--headless", "--return", "--overwrite", "-f", "asciicast-v2"]
    size = ["--window-size", "76x21"]
    run(["asciinema", "rec", *options, *size, "-c", session, str(cast)], work)
    theme = ["--term", "xresources", "--profile", str(HERE / "theme.xresources")]
    files = ["--in", str(cast), "--out", str(svg)]
    run(["svg-term", *files, "--window", *theme], work)
    still_at = halfway(cast.read_text(encoding="utf-8"))
    return finish(svg.read_text(encoding="utf-8"), still_at)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the README demo.")
    parser.add_argument("--out", type=Path, default=ROOT / "docs/assets/demo.svg")
    out: Path = parser.parse_args().out
    for tool in TOOLS:
        if shutil.which(tool) is None:
            sys.exit(f"{tool} is not installed, and recording the demo needs it")
    with tempfile.TemporaryDirectory(prefix="ps5kit-demo-") as work:
        svg = record(Path(work))
    fresh = out.with_suffix(".tmp")
    fresh.write_text(svg, encoding="utf-8")
    fresh.replace(out)


if __name__ == "__main__":
    main()
