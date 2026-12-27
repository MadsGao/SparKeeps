#!/bin/sh
set -eu
umask 077
root=$(cd "$(dirname "$0")/.." && pwd)
exec python3 -I -B "$root/backend/lgk/cli_install.py" "$@"
