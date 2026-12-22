# Debian 12 (bookworm) egress wrapper — completed 2026-12-22

Status: **done and verified on Debian 12** (container: Xvfb `:1` + XFCE4,
user-local install, no root, stock `opencode-cli` 1.19.6 engine built from
`scripts/build-linux.sh`).

This directory is a small add-on, not a fork of the app: it lets the stock
Arcode build run with **selectable egress — Tor or Cloudflare WARP** — the same
way LarpCode did, without patching the Electron bundle.

## Why an external egress layer is needed

1. **The in-app Shield / Egress dialog is inert on the stock engine.**
   The renderer calls `/_arcodeapp/egress/*` (fallback `/_olliecode/*`) on the
   local engine. The npm `opencode-linux-x64` 1.19.6 binary contains none of
   those route strings, so the dialog never leaves `Shield: Connecting`.
2. **The engine's Bun fetch rejects SOCKS proxies.**
   `HTTPS_PROXY=socks5://127.0.0.1:9150` and `socks5h://...` both fail with
   `TypeError: UnsupportedProxyProtocol`, and `models.dev` cannot be fetched.
   An `http://` proxy URL works, hence the local HTTP -> SOCKS5 bridge.
3. **Minimal XFCE sessions do not put `~/.local/bin` on `PATH`.**
   The desktop entry ships `Exec=arcode`; it has to be rewritten to an absolute
   path or the menu entry silently does nothing.
4. **Engine data directory is not backward compatible with a newer fork.**
   Pointing the stock engine at an `opencode.db` written by a newer fork aborts
   with `Database is not empty and has no session table`. Keep the data
   directory clean for Arcode.

## What gets installed

| File | Role |
| --- | --- |
| `~/.local/bin/arcode-egress-bridge.py` | stdlib Python bridge: `127.0.0.1:18081 -> Tor 9150`, `127.0.0.1:18082 -> WARP 40000` (HTTP CONNECT + absolute-form GET) |
| `~/.local/bin/arcode` | wrapper: reads `~/.config/arcode-egress`, keeps the bridge alive, exports `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` + `NO_PROXY=127.0.0.1,localhost,::1`, then execs `~/.local/lib/arcode/arcode` |
| `~/.local/bin/arcode-cli` | bundled engine (`opencode-cli` 1.19.6) with the same egress env; full CLI, no GUI needed |
| `~/.local/bin/arcode-egress` | switch + restart: `tor`, `warp`, `direct`, `status` |
| `~/.config/arcode-egress` | persisted mode, default `tor` |
| `~/.local/share/applications/ai.arcode.desktop` | `Exec=` rewritten to the wrapper's absolute path |

## Install

```bash
bash scripts/build-linux.sh
bash installer/linux/install.sh --from build/linux/arcode
bash linux/debian/install-debian.sh
```

Prerequisites that must already be running on the host:

- Tor with `SocksPort 127.0.0.1:9150`
- Cloudflare WARP client (`warp-svc`, `warp-cli status` = Connected) exposing
  its local SOCKS5 proxy on `127.0.0.1:40000`

## Use

```bash
arcode-egress status        # mode, bridge state, egress IP (cdn-cgi/trace)
arcode-egress tor           # route through Tor, restart Arcode
arcode-egress warp          # route through Cloudflare WARP, restart Arcode
arcode-egress direct        # no proxy
```

`arcode` / the desktop menu entry both go through the wrapper, so the selected
mode applies to Electron and to the engine it spawns. `arcode` is the **GUI
desktop app**, not a CLI: a second invocation from SSH exits immediately with
only harmless D-Bus warnings because Electron hands off to the window that is
already open. Use `arcode-egress <mode>` to restart it.

For terminal work use the bundled engine directly through `arcode-cli`
(same egress, no DISPLAY needed):

```bash
arcode-cli --version           # 1.19.6
arcode-cli models              # list providers/models via the selected egress
arcode-cli run "hello"         # one-shot prompt
arcode-cli                     # interactive TUI (opencode CLI)
arcode-cli serve               # headless server, equivalent to what the GUI spawns
arcode-cli attach http://127.0.0.1:4096
```

### Free-model 429 auto-reset (FC-equivalent)

`arcode-usage-reset.py` ports FocusCode's usage-reset logic to Debian: it clears
stored auth / wipes `opencode.db` (with backup), rotates `larpcode-fingerprint.json`,
then rotates WARP **registration** (`disconnect` / `registration delete` /
`registration new` / `connect`) and falls back to Tor `SIGNAL NEWNYM`, confirming
each exit with a real isolated-XDG CLI probe before returning.

```bash
arcode-usage-reset.py probe     # probe current exit (OK / LIMITED)
arcode-usage-reset.py rotate    # rotate WARP registration once + probe
arcode-usage-reset.py tor       # rotate Tor NEWNYM loop + probe
arcode-usage-reset.py reset     # full clear-auth + wipe + WARP -> Tor loop
arcode-usage-reset.py auto 300  # daemon: probe every 300s, auto-reset on 429
```

`arcode-cli` automatically runs a pre-flight 429 probe before `run` / `-m` /
`--model` calls and triggers `do_reset()` when the current exit is free-limited.
Set `ARCODE_NO_AUTO_RESET=1` to skip this check. Note that this only fixes local
state and exit selection: if opencode.ai's free pool is globally cooling, every
exit returns `Free usage limit reached` until the upstream window reopens.

`serve` is only one subcommand of the CLI, not a limitation. The GUI itself
starts `opencode-cli serve --hostname 127.0.0.1 --port 0` as its background
service.

## Verified on the Debian 12 host (2026-12-22)

| Check | Result |
| --- | --- |
| `arcode-egress tor` | engine env `HTTPS_PROXY=http://127.0.0.1:18081`; `ss` shows `opencode-cli -> 18081 -> 9150`; egress `cdn-cgi/trace` gives a Tor exit (`warp=off`) |
| `arcode-egress warp` | engine env `HTTPS_PROXY=http://127.0.0.1:18082`; `ss` shows bridge -> `40000`; egress `104.28.222.47 warp=on loc=SG` |
| Engine `models.dev` fetch | no `Failed to fetch models.dev` in `~/.local/share/opencode/log/opencode.log`; UI reports 75+ providers connected |
| Dead-proxy control | `HTTPS_PROXY=http://127.0.0.1:18099` -> `ECONNREFUSED`, proving the engine honours the variable |
| Window | `xwininfo` shows `arcode` 1279x799 on `DISPLAY=:1` |
| `env -u DISPLAY arcode` from SSH | wrapper defaults `DISPLAY=:1`; window opens and UI reports 75+ providers |
| `arcode` while a window is open | exit 0, D-Bus warnings only, existing `arcode` window stays (Electron single-instance handoff) |
| `arcode-cli --version` / `models` | `1.19.6`; model list returned through `HTTPS_PROXY=http://127.0.0.1:18081` |

## Caveats

- `warp-svc` and `tor` are not started by this wrapper; after a container
  restart start them first, then `arcode-egress <mode>`.
- WARP's local SOCKS5 proxy occasionally answers `0x04 host unreachable` under
  rapid reconnects; a retry succeeds.
- The in-app Shield dialog still shows `Connecting`; ignore it, egress is
  controlled by `arcode-egress`.
- SSH sessions do not inherit `DISPLAY`; the wrapper exports `DISPLAY=:1` when
  it is unset. The `dbus/bus.cc: Could not parse server address` warning that
  follows is harmless (no session bus in the container) and does not block the UI.
- Uninstall: `bash linux/debian/install-debian.sh --uninstall`.
