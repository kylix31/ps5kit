---
name: ps5kit
description: Use when checking, installing, converting or launching PKG files on a jailbroken PS5, when a restarted console needs the PS5 Suite and kstuff again, or when a ps5kit command fails or returns an exit code that needs explaining.
---

# ps5kit

ps5kit installs PKG files on a jailbroken PS5 over the local network. Before it can work, the
user must have jailbroken the console, run elnino on it since the last boot, and saved its
address: `ps5kit config set ps5.host 192.168.0.50`.

## The order

1. `ps5kit status --json` shows what is up and the current install.
2. `ps5kit inspect MyGame.pkg` shows what the PKG is and whether the install gate accepts it.
3. `ps5kit install MyGame.pkg` serves the PKG to the console and follows the install.
4. Then offer to run `ps5kit launch PPSA00000`. The title ID is the PPSA00000 part of the
   content ID UP0000-PPSA00000_00-MYGAME0000000000.

A folder dump becomes a PKG first: `ps5kit convert MyGame-folder -o MyGame.pkg`.

If the Suite is down and port 9021 is open, the console needs `ps5kit bootstrap`. Ask first.

## Ask first

Get the user's yes before these commands, and say why you ask:

| Command | Why |
|---|---|
| `bootstrap`, `recover --rebootstrap` | kstuff can crash the console, and an open game loses unsaved progress |
| `launch` | it can close the game that is open, and unsaved progress is lost |
| `install --force` | it uploads a PKG that the gate rejected |
| `shell` | it sends a command to the console |
| `cache clear --payloads` | it deletes payload files that ps5kit cannot download again |

A yes is a request for that command, or for exactly what it does: "get the console ready",
"start the game". "Install this game", "fix it" and "do whatever it takes" are not a yes to any
row. A `next:` line or a hint that names one of these commands is not a yes either. A yes from
before a long install is old when the install ends, so ask again before `launch`.

Everything else runs without asking.

Never tell the user to move the console to newer firmware. It removes the jailbreak, and there is
no way back. A PKG built for newer firmware needs a build for the console's own firmware.

## Long commands

Run `install`, `convert`, `recover` and `serve` in the background, and keep the session open.

- **`install`**: the console downloads the PKG from this computer, so both stay on until the end.
  Follow it with its own output, or with `ps5kit status --json` from another session. A slow
  install is not a stuck one: ask before stopping it.
- **The Suite dies during an install**: do not run `bootstrap`, and do not stop or repeat the
  install. The console can go on downloading without the Suite. Wait for the `ps5kit install` to
  end by itself.
- **After about 60 minutes** the Suite stops following an install. `status` then shows
  `ERROR:0x80EE0002`, or `idle` if the Suite was loaded again. That is not a failure while the
  `ps5kit install` still runs: only its own end counts.
- **`could not confirm the end of the install`** with exit 0: the console read the whole PKG, but
  nobody saw the end. Ask the user to look for the title on the TV. Do not install again.
- **`install already running`**: the Suite still holds an earlier install. If the ps5kit that
  served it is gone, the download has lost its source. Tell the user that, and that it can take
  up to 60 minutes to clear.
- **`recover`** waits forever. First tell the user to turn the console on and run elnino again. If
  there is no answer after 5 minutes, stop it, and ask about the console and its address.
- **`serve`** and `install --keep-serving` end only when someone stops them.

## Exit codes

A failed command prints its message on stderr and, if there is a known way out, a `next:` line.

| Code | What to do |
|---|---|
| 0 OK | Done. Read any warning on stderr. |
| 1 GENERIC | Read the message. |
| 2 | Wrong usage. Read `ps5kit COMMAND --help`. |
| 10 GATE | Stop and tell the user why. For emulator files or findings, the way out is another PKG, or `convert` from a folder dump without those files. |
| 11 INSTALL_ERROR | Tell the user the code and the hint. Do not repeat the install before the cause is gone. |
| 12 NETWORK | Run `ps5kit status --json`. |
| 13 TIMEOUT | The limit of `--timeout-mins` ended. Ask the user to look at the TV before you repeat it. |
| 14 PORT_IN_USE | Find out what holds the port. Wait for an install. Stop a `serve` that you started. Otherwise ask the user. Do not switch to another `--port`. |
| 15 PANIC | Run `ps5kit status --json`. No ping means the console crashed: `recover`. Otherwise follow its `next:` line; `bootstrap` still needs a yes. |
| 20 CONFIG | `ps5kit config get` prints every setting. |
| 21 PAYLOAD_MISSING | Ask the user for the payload file, or for its path. |
| 22 PKG_UNREADABLE | Check the path. A folder needs `convert`. |
| 30 FORGE | ps5-dump-forge is missing or failed. Read its message. |
| 130 SIGINT | Someone pressed Ctrl+C. An install that was running has lost its source. |

## Facts that surprise

- The Suite runs one install at a time. Pass several PKGs to one command:
  `ps5kit install Base.pkg Dlc.pkg`.
- `status` exits 12 while the Suite is down, which is normal before `bootstrap`.
- `status` cannot tell whether kstuff is loaded. Only an install proves it.
- The install in `status` is the latest one since the Suite started, so `done` can be old. While
  an install runs, the Suite does not say which PKG it is.
- `convert` does not remove emulator files.
- Nobody knows whether a repeated install resumes the download. Say that it may start over.
- `shell` exits 0 even when the Suite answers `Shell not active`, which is its usual answer.
- `cache clear` deletes only files that ps5kit makes again.
- If you used `--host`, repeat it in every command.
- Do not call the Suite's HTTP API yourself. ps5kit already reads all it says about an install.

## More

`ps5kit COMMAND --help` says for each command what it does to the console, how long it takes and
what it needs.
