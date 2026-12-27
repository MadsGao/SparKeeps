#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

# Use the locked environment prepared by start.sh.
python=.venv/bin/python
runtime="$("$python" -c 'import sys; print(sys.base_prefix)')"
packages="$("$python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
version="$("$python" -c 'import sys; print(f"python{sys.version_info.major}.{sys.version_info.minor}")')"
mkdir -p dist/builds.noindex
cache="$PWD/dist/module-cache"
sparkle="${SPARKEEPS_SPARKLE_DIR:-$PWD/dist/sparkle-2.10.1}"
[ -d "$sparkle/Sparkle.framework" ] || {
    printf '%s\n' "缺少 Sparkle 2.10.1，请参见 docs/release-process.md。" >&2
    exit 1
}
public_key="$("$sparkle/bin/generate_keys" --account com.madsgao.lingganku -p)"
stage="$(mktemp -d "$PWD/dist/builds.noindex/build.XXXXXX")"
app="$stage/灵感库.app"
contents="$app/Contents"
resources="$contents/Resources"
mkdir -p "$contents/MacOS" "$contents/Library/LaunchAgents" "$resources/project/backend" "$resources/browser-engines"

cp desktop/Info.plist "$contents/"
/usr/libexec/PlistBuddy -c "Add :SUPublicEDKey string $public_key" "$contents/Info.plist"
if [ -n "${SPARKEEPS_TEST_FEED:-}" ]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier com.madsgao.lingganku.updatetest" "$contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Add :SparKeepsUpdateTest bool true" "$contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :SUFeedURL $SPARKEEPS_TEST_FEED" "$contents/Info.plist"
fi
if [ -n "${SPARKEEPS_TEST_BUILD:-}" ]; then
    /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $SPARKEEPS_TEST_BUILD" "$contents/Info.plist"
fi
mkdir "$resources/project/prototype"
cp prototype/index.html "$resources/project/prototype/"
PYTHONPATH="$PWD/backend" "$python" desktop/bundle_release_notes.py "$contents/Info.plist" docs/release-notes "$resources/project/prototype/index.html"
mkdir "$contents/Frameworks"
ditto "$sparkle/Sparkle.framework" "$contents/Frameworks/Sparkle.framework"
cp "$sparkle/LICENSE" "$resources/Sparkle-LICENSE.txt"
cp desktop/*.service.plist "$contents/Library/LaunchAgents/"
install -m 755 desktop/service.sh "$resources/service.sh"
swiftc -parse-as-library -module-cache-path "$cache" -target arm64-apple-macosx13.5 -O -F "$sparkle" -framework Sparkle \
    -Xlinker -rpath -Xlinker @executable_path/../Frameworks \
    desktop/Lingganku.swift desktop/DesktopUpdates.swift desktop/DesktopUpdateArchive.swift -o "$contents/MacOS/Lingganku"
swift -module-cache-path "$cache" desktop/Icon.swift desktop/assets/lingganku-logo.png "$resources/Lingganku.icns"

rsync -a --exclude __pycache__ backend/lgk "$resources/project/backend/"
# Only the two payloads consumed by lgk.cli_install belong in the bundle.
for source in cli cli/sparkeeps skills skills/sparkeeps skills/sparkeeps/SKILL.md; do
    [ ! -L "$source" ] || { echo "拒绝打包符号链接 $source" >&2; exit 1; }
done
mkdir -p "$resources/project/cli" "$resources/project/skills/sparkeeps"
install -m 755 cli/sparkeeps "$resources/project/cli/sparkeeps"
install -m 644 skills/sparkeeps/SKILL.md "$resources/project/skills/sparkeeps/SKILL.md"
mkdir -p "$resources/project/backend/cloud"
rsync -a --exclude __pycache__ --exclude tests backend/cloud/desktop_sync "$resources/project/backend/cloud/"
rsync -a --exclude /index.html prototype/ "$resources/project/prototype/"
PYTHONPATH="$PWD/backend" "$python" desktop/bundle_release_notes.py --check "$contents/Info.plist" docs/release-notes "$resources/project/prototype/index.html"
rsync -a --exclude site-packages --exclude __pycache__ "$runtime/bin" "$runtime/lib" "$resources/python/"
if [ "${SPARKEEPS_PUBLIC_BUILD:-0}" = 1 ]; then
    "$python" desktop/build_components.py "$resources"
else
    rsync -a --exclude __pycache__ "$packages/" "$resources/python/lib/$version/site-packages/"
    browser="$(PYTHONPATH="$PWD/backend" "$python" desktop/capture_components.py data/browser-engines)"
    rsync -a --exclude DEPENDENCIES_VALIDATED "$browser/" "$resources/browser-engines/"
fi
if [ "${SPARKEEPS_PUBLIC_BUILD:-0}" = 1 ]; then
    ffmpeg="$PWD/dist/ffmpeg-source/runtime"
    [ -x "$ffmpeg/ffmpeg" ] || sh desktop/build_release_ffmpeg.sh
    ditto "$ffmpeg" "$resources/media-tools"
    cp release-page/LICENSE.txt "$resources/SparKeeps-LICENSE.txt"
    cp release-page/THIRD-PARTY.md "$resources/THIRD-PARTY.md"
    PYTHONPATH="$resources/asr-engine" "$resources/python/bin/python3" -sB desktop/collect_notices.py "$resources"
    PYTHONPATH="$resources/asr-engine" "$resources/python/bin/python3" -sB -c 'import mlx_whisper, mlx.core as mx; mx.eval(mx.array([1]))'
else
    "$python" desktop/build_media_tools.py "$resources/media-tools"
fi
"$resources/media-tools/ffmpeg" -version >/dev/null
"$resources/media-tools/ffprobe" -version >/dev/null
"$resources/python/bin/python3" -B -c 'import importlib.util; import fastapi, playwright'
# Validate the exact isolated runtime used by copied pairing instructions.
"$resources/python/bin/python3" -IB -c 'from keyring.backends.macOS import Keyring; assert Keyring.priority > 0'
"$resources/python/bin/python3" -IB "$resources/project/cli/sparkeeps" pair --help >/dev/null
codesign --force --sign - "$app"
codesign --verify --strict "$app"
printf '\n%s\n' "$app"
