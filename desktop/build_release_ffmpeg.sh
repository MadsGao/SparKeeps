#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
work="$PWD/dist/ffmpeg-source"
version=8.1
sha=b072aed6871998cce9b36e7774033105ca29e33632be5b6347f3206898e0756a
mkdir -p "$work"
archive="$work/ffmpeg-$version.tar.xz"
[ -f "$archive" ] || curl -fLsS "https://ffmpeg.org/releases/ffmpeg-$version.tar.xz" -o "$archive"
printf '%s  %s\n' "$sha" "$archive" | shasum -a 256 -c -
source="$work/ffmpeg-$version"
[ -d "$source" ] || tar -xf "$archive" -C "$work"
prefix="$work/install"
export MACOSX_DEPLOYMENT_TARGET=13.0
cd "$source"
./configure --prefix=/usr/local --enable-shared --disable-static \
    --disable-gpl --disable-nonfree --disable-version3 --disable-autodetect \
    --disable-ffplay --disable-doc --disable-network --install-name-dir=@loader_path
make -j "$(sysctl -n hw.logicalcpu)"
make install DESTDIR="$prefix"
prefix="$prefix/usr/local"
mkdir -p "$work/runtime"
cp "$prefix/bin/ffmpeg" "$prefix/bin/ffprobe" "$work/runtime/"
for library in "$prefix"/lib/*.dylib; do
    [ -L "$library" ] || cp "$library" "$work/runtime/"
done
for library in "$prefix"/lib/*.dylib; do
    if [ -L "$library" ]; then ln -sf "$(readlink "$library")" "$work/runtime/$(basename "$library")"; fi
done
cp COPYING.LGPLv2.1 "$work/runtime/"
cp ffbuild/config.log "$work/ffmpeg-build-config.log"
"$work/runtime/ffmpeg" -version
"$work/runtime/ffprobe" -version
