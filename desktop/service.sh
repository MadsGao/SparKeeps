#!/bin/sh
set -eu
umask 077

support="${LGK_DESKTOP_SUPPORT:-$HOME/Library/Application Support/灵感库}"
mkdir -p "$support"
exec >>"$support/desktop-service.log" 2>&1
resources="$(cd "$(dirname "$0")" && pwd)"
if [ -z "${LGK_DATA:-}" ]; then
    LGK_DATA="$support/data"
    if [ -f "$support/data-directory" ]; then
        LGK_DATA="$(cat "$support/data-directory")"
        if [ ! -f "$LGK_DATA/library.sqlite3" ]; then
            printf '%s\n' "找不到灵感库数据目录：$LGK_DATA" >&2
            exit 1
        fi
    fi
fi
mkdir -p "$LGK_DATA"

if [ -f "$support/credential-path" ]; then
    LGK_CREDENTIAL_PATH="$(cat "$support/credential-path")"
    export LGK_CREDENTIAL_PATH
fi
LGK_DESKTOP_BUILD="$(/usr/libexec/PlistBuddy -c 'Print CFBundleVersion' "$resources/../Info.plist")"
if [ -f "$resources/components.json" ]; then
    export LGK_COMPONENT_MANIFEST="$resources/components.json" LGK_COMPONENT_ROOT="$support/components"
fi
export LGK_DESKTOP_BUILD
export LGK_DESKTOP_SUPPORT="$support"
export LGK_DATA LGK_NO_OPEN=1 PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$resources/project/backend"
export PLAYWRIGHT_BROWSERS_PATH="$resources/browser-engines"
export PATH="$resources/media-tools:/usr/bin:/bin:/usr/sbin:/sbin"
cd "$LGK_DATA"
exec "$resources/python/bin/python3" -m lgk
