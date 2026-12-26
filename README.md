<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <img src="docs/assets/logo-light.svg" alt="ps5kit: a pixel cargo ship with a crate on board, next to the name and a terminal cursor" width="420">
  </picture>
</p>

<h3 align="center">Your PS5 takes deliveries now.</h3>

<p align="center">
  Install PKGs on a jailbroken PS5 (firmware 14.20) from your terminal.<br>
  You pick the PKG. A tiny spaceship flies it over.
</p>

<p align="center">
  <img src="docs/assets/demo.svg" alt="Terminal recording: ps5kit bootstrap ticks off six steps, then ps5kit install flies a small ship to 100% and leaves a receipt" width="760">
  <br>
  <sub>Real ps5kit, fake console, fast clock.</sub>
</p>

## Get on board

```sh
pipx install git+https://github.com/kylix31/ps5kit
```

or

```sh
uv tool install git+https://github.com/kylix31/ps5kit
```

## Before you launch

- **A computer with Linux or macOS** and Python 3.11 or newer, on the same local network as
  the console. Windows is not supported: it lacks `ping -c`, POSIX signals and symlinks that
  ps5kit relies on.
- **A PS5 on firmware 14.20** with the kstuff jailbreak already applied, and the elnino DNS
  configured, so that `elfldr` listens on TCP 9021.
- **Two payloads in `~/.cache/ps5kit/payloads/`:** `ps5_suite_server.elf` from
  [PS5-Suite](https://github.com/manos555555/PS5-Suite) and `kstuff.elf` from
  [ElKerninoStuff](https://github.com/Fenix46/kstuff-ng-14.xx).
  - Do not use the upstream kstuff-ng releases: v1.05 declares support only up to firmware
    13.60.
  - If you downloaded the Suite v8.2.0 payload before 2026-12-26, download it again: the first
    upload does not start on firmware 14.20
    ([issue 22](https://github.com/manos555555/PS5-Suite/issues/22)).
- **[`ps5-dump-forge`](https://github.com/quer3q/ps5-dump-forge)** on `PATH` or set in
  `tools.dump_forge`. Only `inspect`, `install` and `convert` need it.

## First flight

```sh
ps5kit config set ps5.host 192.168.x.y
ps5kit bootstrap
ps5kit install MyGame.pkg
```

> [!WARNING]
> kstuff can cause a kernel panic. The console then reboots and loses the jailbreak until you
> run elnino again, so close your games before `bootstrap`. If it happens, `ps5kit recover`
> waits for the console and prints the steps to reconnect.

## What is in the hold

| Command | What it does |
|---|---|
| `status` | Is the console awake? |
| `bootstrap` | Send the Suite and kstuff payloads |
| `inspect` | X-ray a PKG before it boards |
| `install` | Fly one or more PKGs to the console |
| `launch` | Start an installed title |
| `convert` | Pack a folder dump into a PKG |
| `recover` | Wait for the console after a kernel panic |

Every command, option and exit code is in [the manual](docs/commands.md).

## Autopilot

Flying with a coding agent? ps5kit carries its own flight school. `ps5kit --skill` prints a
skill: the order of the commands, how long to wait, and when to ask you before touching the
console. Save it where your agent looks:

```sh
mkdir -p ~/.agents/skills/ps5kit
ps5kit --skill > ~/.agents/skills/ps5kit/SKILL.md
```

opencode, Codex and Gemini CLI read that folder. For Claude Code, use `~/.claude/skills/ps5kit`
instead. The file is a copy, so save it again after you upgrade ps5kit.

## Reporting problems

[Open an issue](https://github.com/kylix31/ps5kit/issues) with the PKG title, the firmware version, the error text
and the output of the command with `--verbose`. That output shows local addresses and file
paths: remove what you do not want public.

## Fine print

ps5kit ships no games and will not help you find any. It is not affiliated with Sony. MIT
license.
