# ps5kit commands

ps5kit is a command-line tool for a PS5 on firmware 14.20 running the kstuff jailbreak.
It installs, converts and manages PKG files over the local network: it sends the payloads,
checks a PKG before uploading it, serves it to the console and follows the install. To install
it, see the [README](../README.md).

## Commands

The commands that talk to the console accept `--host IP` (override `ps5.host`), `--save`
(persist `--host`), `--host-ip IP` (the address advertised to the console) and `--port N`
(the port of the local file server, default 18995).

`ps5kit COMMAND --help` says what a command does to the console, how long it takes and what it
needs. `ps5kit --skill` prints a skill for coding agents, see the
[README](../README.md#autopilot).

### status

`ps5kit status [--json] [--timeout SECONDS] [--verbose]`

Probe the console and print its state. Exits 12 if ping or the Suite HTTP API fails. Before
`bootstrap`, it normally reports the Suite as down and exits 12.

The `install` row shows the latest install since the Suite started: its stage and percentage,
`done` with the content ID, the error, or `idle`. A `done` can therefore be old, and a running
install does not say which PKG it is. In the JSON, `install` is `null` when the Suite did not
answer. About 60 minutes into an install the Suite stops following it and the row shows
`ERROR:0x80EE0002`; while `ps5kit install` still runs, that is not a failure.

```sh
ps5kit status --json
```

### bootstrap

`ps5kit bootstrap [--suite PATH] [--kstuff PATH] [--wait-elfldr-secs N] [--verbose]`

Send the Suite ELF, then the kstuff ELF, and check that the console is still up. It waits
up to 120 seconds by default for port 9021.

```sh
ps5kit bootstrap --wait-elfldr-secs 300
```

### inspect

`ps5kit inspect PKG [--json] [--strict-fw] [--verbose]`

Read a PKG and apply the install gate, without a console. The gate blocks on emulators,
findings, content that is not a PS5 PKG and, with `--strict-fw`, newer firmware.

```sh
ps5kit inspect MyGame.pkg
```

### install

`ps5kit install PKG... [--force] [--reinstall] [--strict-fw] [--crc PATH] [--keep-serving] [--timeout-mins N] [--verbose]`

Check, serve and install each PKG in argument order, stopping at the first failure.
`--force` uploads despite the gate, `--crc` works with a single PKG only, and
`--reinstall` has no effect in this version.

```sh
ps5kit install Base.pkg Update.pkg Dlc.pkg
```

An install has no deadline: it goes on for as long as the console answers or reads the PKG.
After 5 minutes in a row with neither, it stops with exit code 12, unless the console had
already read the whole PKG (see `SENT` below). After 10 minutes without progress it only
warns, and you decide whether to press Ctrl+C. To set a limit for each PKG, use
`--timeout-mins N`.

The Suite itself stops following an install after about 60 minutes, and forgets it when it is
loaded again. ps5kit then goes on by what the console reads from it:

- The console read at least 99% of the PKG, and then nothing for 5 minutes: the exit code is 0,
  the warning `could not confirm the end of the install` asks you to check the title on the
  TV, and the receipt says `SENT` instead of `INSTALLED`. The receipt appears only in a
  terminal, so a script must look for the warning on stderr.
- It read less than that, and then nothing for 60 minutes: the exit code is 11. A download
  that you paused on the TV looks the same, so add `--keep-serving` for a longer pause.

### launch

`ps5kit launch TITLE_ID [--verbose]`

Launch an installed title and print its app id. If a game is open, the Suite closes the game
first, and unsaved progress is lost. ps5kit then says so on stderr.

```sh
ps5kit launch PPSA00000
```

### convert

`ps5kit convert FOLDER -o OUT.pkg [--kraken fast|balanced|smallest|stored] [--threads N]`

Build a PKG from a folder dump, without a console.

```sh
ps5kit convert ./MyGame-app0 -o MyGame.pkg --kraken balanced
```

### serve

`ps5kit serve PKG [--crc PATH]`

Serve a PKG over HTTP without asking the console to install it. The URLs are printed on
stderr. Stop it with Ctrl+C, which exits 130.

```sh
ps5kit serve MyGame.pkg
```

### recover

`ps5kit recover [--rebootstrap] [--verbose]`

After a kernel panic, wait until the console answers ping and print the reconnect steps.
`--rebootstrap` then runs `bootstrap`.

```sh
ps5kit recover --rebootstrap
```

### shell

`ps5kit shell CMD [--verbose]`

Run a command through the Suite and print the raw reply. Best effort: the Suite on
firmware 14.20 is expected to answer `Shell not active`, and binary output is not
preserved.

```sh
ps5kit shell "ls /data"
```

### cache clear

`ps5kit cache clear [--payloads]`

Delete the cached CRC sidecars. `--payloads` also deletes the payload ELFs stored in the
cache.

```sh
ps5kit cache clear
```

### config set

`ps5kit config set KEY VALUE`

Write one value to `~/.config/ps5kit/config.toml` (`$XDG_CONFIG_HOME` is respected). The
file is rewritten, so comments in it are lost.

```sh
ps5kit config set tools.dump_forge ~/.local/bin/ps5-dump-forge
```

The keys are `ps5.host`, `ps5.firmware`, `payloads.suite_elf`, `payloads.kstuff_elf`,
`server.port`, `server.bind`, `server.host_ip`, `recover.dns`, `tools.dump_forge` and
`ui.animations`.

### config get

`ps5kit config get [KEY] [--json]`

Print the effective value of one key, or of every key.

```sh
ps5kit config get ps5.host
```

## Rebuild path

When a PKG does not pass the gate or fails to install, rebuild it from a folder dump and
install the result:

```sh
ps5kit convert FOLDER -o OUT.pkg && ps5kit install OUT.pkg
```

## Animations and the receipt

On a terminal at least 40 columns wide:

- `install` and `convert` fly a small ship across the screen at the real percentage, and
  the percentage also shows in the tab title. They end with a receipt: what finished, how
  long it took and, for a single PKG, the command to run next. `install` adds the average
  speed. After a failure, the receipt has the reason and the PKGs that were not attempted.
- `bootstrap` and `recover` show a checklist, one line per step that really happened.
- `ps5kit` with no arguments shows its name for up to a second before the help.
- An `install` or `convert` longer than 60 seconds rings the terminal bell when it ends,
  once for success and three times for a failure. A success also ends in a short burst of
  fireworks, unless the receipt is too long or too wide for the screen.

On a terminal, only the lines you need show: what is being installed, the warnings, the ship
and the receipt. To see the technical lines too, such as every request and every poll, run
`ps5kit install MyGame.pkg --verbose`. A file always gets all of them:
`ps5kit install MyGame.pkg 2> install.log`. Some terminals leave the last tab title in place
after the command ends.

Pipes and files get no animation, title, bell or receipt, and a script sees the same exit
codes either way. Narrower terminals get the plain progress bar and the receipt.

To turn all of it off and keep the plain bar and the receipt:

```sh
ps5kit config set ui.animations false
```

`NO_COLOR` is respected: it removes the colors, not the movement.

## Scripting

Branch on the exit code, not on the output text.

| Code | Name | Meaning |
|------|------|---------|
| 0 | `OK` | Success. For `install`, also a PKG that was read but not confirmed, see [install](#install) |
| 1 | `GENERIC` | Any other failure |
| 10 | `GATE` | The install gate blocked the PKG |
| 11 | `INSTALL_ERROR` | The console reported an install error or stopped reading the PKG, or the Suite did not start the install |
| 12 | `NETWORK` | The console could not be reached, or went silent during an install |
| 13 | `TIMEOUT` | An install did not finish within `--timeout-mins` |
| 14 | `PORT_IN_USE` | The local server port is taken |
| 15 | `PANIC` | Likely kernel panic after kstuff, or port 9021 never opened |
| 20 | `CONFIG` | Missing or invalid configuration |
| 21 | `PAYLOAD_MISSING` | A payload ELF was not found |
| 22 | `PKG_UNREADABLE` | A PKG or CRC file is missing or unreadable |
| 30 | `FORGE` | `ps5-dump-forge` is missing or failed |
| 130 | `SIGINT` | Interrupted |

Usage errors exit 2, for example an unknown option or a missing argument.

A failure with a known way out ends with one more line on stderr, which starts with `next: `:

```text
ps5 host not set
next: ps5kit config set ps5.host <ip>, or pass --host <ip>
```

## Limitations

### Stale-ERROR limitation

The console reports only the result of its latest install job, and an error does not name
the PKG it belongs to. Before a chain starts, `install` reads that status once and ignores
an identical `DONE:` or `ERROR:` reply one time, so the failure of an earlier run does not
fail the new one immediately. This is a best effort: an older error that shows up only
after the new install was submitted is still reported as the new one's failure.

More caveats are listed in [`CHANGELOG.md`](../CHANGELOG.md).
