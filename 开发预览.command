#!/bin/zsh
set -eu
cd "${0:A:h}"
if /usr/bin/curl -fsS --max-time 1 http://localhost:8766/__preview_revision 2>/dev/null | /usr/bin/grep -Eq '^[0-9]+$'; then
  exec /usr/bin/open 'http://localhost:8766/__preview#/overview'
fi
export PYTHONPATH="$PWD/backend"
exec .venv/bin/python -m lgk.preview
