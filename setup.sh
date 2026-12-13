#!/usr/bin/env bash
# TAKOTA – setup and start on Linux.
#
#   bash setup.sh                       check Python and tkinter, open the window
#   bash setup.sh --headless ARGS…      no window: hands ARGS to takota.py, e.g.
#                                       bash setup.sh --headless build --out /opt/tak/webcontent/update plugins.zip
#
# Servers do not need this script at all:  python3 takota.py build …
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

say()  { printf '  %s\n' "$*"; }
fail() { printf '  ✗  %s\n' "$*" >&2; exit 1; }

install_pkg() {   # install_pkg APT-NAME DNF-NAME PACMAN-NAME ZYPPER-NAME
    if command -v apt-get >/dev/null; then sudo apt-get install -y "$1"
    elif command -v dnf >/dev/null; then sudo dnf install -y "$2"
    elif command -v pacman >/dev/null; then sudo pacman -S --noconfirm "$3"
    elif command -v zypper >/dev/null; then sudo zypper install -y "$4"
    else return 1
    fi
}

if ! command -v python3 >/dev/null; then
    say "Python 3 is missing — installing …"
    install_pkg python3 python3 python python3 || fail "Please install Python 3 and start again."
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || fail "Python 3.8 or newer is needed (found: $(python3 --version 2>&1))."

if [ "${1:-}" = "--headless" ]; then
    shift
    [ $# -gt 0 ] || set -- --help
    exec python3 "$DIR/takota.py" "$@"
fi

if ! python3 -c 'import tkinter' 2>/dev/null; then
    say "tkinter (for the window) is missing — installing …"
    install_pkg python3-tk python3-tkinter tk python3-tk || true
    python3 -c 'import tkinter' 2>/dev/null || fail "tkinter could not be installed. Without a window:  python3 takota.py build --help"
fi
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    fail "No display found. Without a window:  python3 takota.py build --help"
fi
exec python3 "$DIR/takota_gui.py"
