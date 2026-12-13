#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
: "${UV_CACHE_DIR:=$PWD/.uv-cache}"
: "${UV_PYTHON_INSTALL_DIR:=$PWD/.python}"
export UV_CACHE_DIR UV_PYTHON_INSTALL_DIR
for tool in uv; do
    if ! command -v "$tool" >/dev/null; then
        printf '%s\n' "缺少 $tool，请安装后重新运行。"
        exit 1
    fi
done
uv sync --quiet --locked --no-dev
export PYTHONPATH="$PWD/backend"
export PLAYWRIGHT_BROWSERS_PATH="${LGK_DATA:-$PWD/data}/browser-engines"
if [ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ]; then
    PLAYWRIGHT_BROWSERS_PATH="$(.venv/bin/python desktop/capture_components.py "$PLAYWRIGHT_BROWSERS_PATH")"
else
    .venv/bin/python -m playwright install chromium --no-shell
fi
.venv/bin/python -m lgk
