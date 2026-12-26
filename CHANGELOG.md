# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-26

### Added

- `status`: probe the console (DDP, ping, ports 9021 and 9113, Suite HTTP API) and show the
  current install.
- `bootstrap`: send the Suite and kstuff payloads and check for a kernel panic.
- `inspect`: read a PKG with `ps5-dump-forge` and apply the install gate.
- `install`: gated install of one or more PKGs, with a built-in range server, automatic
  `.crc` sidecar extraction, `--crc`, `--keep-serving`, `--strict-fw` and `--force`. It has
  no deadline unless `--timeout-mins` sets one: it stops when the console goes silent for 5
  minutes, and only warns after 10 minutes without progress. When the Suite stops following
  the install, which it does after about 60 minutes, ps5kit follows it by what the console
  reads.
- `launch`: launch an installed title.
- `convert`: rebuild a folder dump into a PKG with streamed progress.
- `serve`: the range server alone.
- `recover`: wait for the console after a panic, optionally running `bootstrap` again.
- `shell`: run a command through the Suite.
- `cache clear`, `config set` and `config get`.
- Stable exit codes for scripting. A failure with a known way out also prints a `next:` line.
- `--skill`: print a skill for coding agents. The help of each command says what it does to the
  console, how long it takes, what it needs, and when an agent has to ask first.
- Terminal animations: a ship at the real percentage and a final receipt in `install` and
  `convert`, a live checklist in `bootstrap` and `recover`, and a short splash when
  `ps5kit` runs alone. `ui.animations = false` turns them off. Piped output is unchanged.
- `--verbose`: show the technical lines on a terminal. Without it, only the PKG, the warnings,
  the progress and the receipt show. Redirected output is unchanged.

### Known caveats

- `--reinstall` is accepted but does nothing, and it is not saved to `config.toml`.
- Verified by hand on a single console, on firmware 14.20. The silence limit, the
  progress warning and the installs that the Suite stops following were tested only against a
  fake console.
- `shell` is expected to answer `Shell not active` on firmware 14.20, and it does not
  preserve binary output.
- `convert` exits 130 on SIGHUP and SIGTERM too, not only on Ctrl+C. `install`, `bootstrap`
  and `recover` do the same while they are animated, so the terminal is always restored.
- A second interrupt (Ctrl+C, SIGHUP or SIGTERM) during the 30-second grace period of
  `convert` kills `ps5-dump-forge` with SIGKILL, so it may skip its own cleanup.
- If the `ping` binary is missing, `recover` waits forever.
- `serve` prints a traceback and exits 1 on a corrupt or encrypted `.crc` member. Both
  `serve` and `install` do so on bind errors other than "port in use".
- `inspect --json` is verbose: it prints all 11 inspection fields plus the gate result.
- Warnings are plain text, without color.
- `config set` rewrites `config.toml` and drops its comments.
