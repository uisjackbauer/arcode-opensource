#!/usr/bin/env bash
# Author: workb  date: 2026-12-22
# Debian 12 (bookworm) egress wrapper installer for Arcode.
#
# Installs the selectable-egress layer on top of an existing user-local Arcode
# tree (~/.local/lib/arcode):
#   ~/.local/bin/arcode                  wrapper (reads mode, sets HTTPS_PROXY)
#   ~/.local/bin/arcode-cli              bundled engine CLI with the same egress + 429 auto-reset
#   ~/.local/bin/arcode-egress           switch: tor | warp | direct | status
#   ~/.local/bin/arcode-egress-bridge.py local HTTP -> SOCKS5 bridge
#   ~/.local/bin/arcode-usage-reset.py   FC-equivalent reset + 429 auto-rotate (WARP/Tor)
#   ~/.config/arcode-egress              persisted mode (default: tor)
# and rewrites the desktop entry Exec to an absolute path (minimal XFCE sessions
# do not put ~/.local/bin on PATH).
#
# Usage:
#   bash linux/debian/install-debian.sh              # install
#   bash linux/debian/install-debian.sh --uninstall  # restore plain launcher
#   PREFIX=~/.local bash linux/debian/install-debian.sh
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix=${PREFIX:-$HOME/.local}
mode=install

while [ $# -gt 0 ]; do
    case $1 in
        --uninstall) mode=uninstall; shift ;;
        --prefix) prefix=${2:?--prefix needs a path}; shift 2 ;;
        -h|--help) sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) printf 'install-debian: unknown argument: %s\n' "$1" >&2; exit 2 ;;
    esac
done

app="$prefix/lib/arcode"
bin="$prefix/bin"
mode_file="$HOME/.config/arcode-egress"
desktop="$prefix/share/applications/ai.arcode.desktop"

if [ "$mode" = uninstall ]; then
    rm -f -- "$bin/arcode-cli" "$bin/arcode-egress" "$bin/arcode-egress-bridge.py" "$bin/arcode-usage-reset.py"
    ln -sfn -- "../lib/arcode/arcode" "$bin/arcode"
    if [ -f "$desktop" ]; then
        sed -i "s|^Exec=$bin/arcode |Exec=arcode |" "$desktop" || true
    fi
    printf 'Debian egress wrapper removed; %s/bin/arcode is the plain launcher again.\n' "$prefix"
    exit 0
fi

if [ ! -x "$app/arcode" ] || [ ! -f "$app/desktop-pkg/package.json" ]; then
    printf 'install-debian: no Arcode tree at %s (run scripts/build-linux.sh + installer/linux/install.sh first)\n' "$app" >&2
    exit 1
fi

mkdir -p -- "$bin" "$(dirname -- "$mode_file")"
install -m 755 -- "$here/arcode" "$bin/arcode"
install -m 755 -- "$here/arcode-cli" "$bin/arcode-cli"
install -m 755 -- "$here/arcode-egress" "$bin/arcode-egress"
install -m 755 -- "$here/arcode-egress-bridge.py" "$bin/arcode-egress-bridge.py"
install -m 755 -- "$here/arcode-usage-reset.py" "$bin/arcode-usage-reset.py"

if [ ! -f "$mode_file" ]; then
    printf 'tor\n' > "$mode_file"
fi

if [ -f "$desktop" ]; then
    sed -i "s|^Exec=arcode |Exec=$bin/arcode |" "$desktop"
fi

printf 'Debian egress wrapper installed.\n'
printf '  mode file : %s (currently %s)\n' "$mode_file" "$(tr -d '[:space:]' < "$mode_file")"
printf '  GUI       : %s/arcode   (Xvfb :1; second launch hands off to the running window)\n' "$bin"
printf '  CLI       : %s/arcode-cli --version | models | run "..." | serve | attach <url>\n' "$bin"
printf '  switch    : %s/arcode-egress tor|warp|direct|status\n' "$bin"
printf '  reset     : %s/arcode-usage-reset.py probe|rotate|tor|reset|auto [sec]\n' "$bin"
printf 'Prerequisites (must already run on this host):\n'
printf '  tor  SocksPort 127.0.0.1:9150        -> bridge 127.0.0.1:18081\n'
printf '  WARP warp-svc SOCKS5 127.0.0.1:40000 -> bridge 127.0.0.1:18082\n'
