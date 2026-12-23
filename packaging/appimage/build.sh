#!/bin/sh
# Build the AppImage from the last commit. The result goes in dist/. Needs Docker.
set -eu
cd "$(dirname "$0")/../.."
VERSION="$(sed -n "s/^project('listenmark', version: '\([^']*\)'.*/\1/p" meson.build)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p dist "$WORK/src"
git archive HEAD | tar x -C "$WORK/src"
# whisper.cpp v1.9.6
docker build -q --target packed -t listenmark-appimage -f packaging/appimage/Dockerfile \
  --build-arg WHISPER_COMMIT=96ec4d9823e9d0211944172da35f9f29134af990 \
  --build-arg RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d \
  --build-arg STAMP="$(date +%F)" "$WORK/src" >/dev/null
docker run --rm listenmark-appimage tar c -C /out . | tar x -C "$WORK"
mv "$WORK/Listenmark-x86_64.AppImage" "dist/Listenmark-$VERSION-x86_64.AppImage"
mv "$WORK/BUNDLED.txt" "dist/Listenmark-$VERSION-bundled.txt"
ls -l dist/Listenmark-"$VERSION"*
