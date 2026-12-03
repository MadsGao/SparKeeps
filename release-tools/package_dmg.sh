#!/bin/sh
set -eu
app="$1"
output="$2"
codesign --verify --strict "$app"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
ditto "$app" "$stage/灵感库.app"
ln -s /Applications "$stage/Applications"
hdiutil create -srcfolder "$stage" -volname SparKeeps -format UDZO -ov "$output"
hdiutil verify "$output"
(cd "$(dirname "$output")" && shasum -a 256 "$(basename "$output")") > "$output.sha256"
du -sh "$app" "$app/Contents/Resources/python"
ls -lh "$output"
