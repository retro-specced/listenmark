#!/bin/sh
# Try the built AppImage on clean systems without a graphics card. Needs Docker.
# Usage: test.sh FOLDER [SYSTEM...], where the folder has ggml-base.en.bin and
# speech.mp3, .m4a, .ogg, .opus and .flac (whisper.cpp's samples/jfk.wav, converted).
set -eu
cd "$(dirname "$0")/../.."
FILES="$(readlink -f "$1")"; shift
[ $# -gt 0 ] || set -- debian:trixie ubuntu:24.04 ubuntu:26.04 fedora:43 fedora:45 archlinux:latest opensuse/tumbleweed
APP="$(ls "$PWD"/dist/Listenmark-*-x86_64.AppImage | tail -1)"
LOGS="$(mktemp -d)"
one() {
  # Only what every desktop has: a display server, drivers, fonts and certificates.
  timeout 560 docker run --rm -v "$APP:/app:ro,z" -v "$FILES:/files:ro,z" \
    -v "$PWD/packaging/appimage/smoke.py:/smoke.py:ro,z" "$1" sh -c '
    if command -v apt-get; then export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq \
        --no-install-recommends weston dbus libegl1 libgl1-mesa-dri libx11-6 libxcb-render0 libxcb-shm0 libfontconfig1 \
        libharfbuzz0b fonts-dejavu-core ca-certificates
    elif command -v dnf; then dnf -y -q install weston dbus-daemon mesa-libEGL mesa-dri-drivers libX11 fontconfig \
        harfbuzz dejavu-sans-fonts util-linux
    elif command -v pacman; then pacman -Syu --noconfirm -q weston dbus mesa libx11 fontconfig harfbuzz ttf-dejavu
    else zypper -q -n install weston dbus-1-daemon Mesa-libEGL1 Mesa-dri libX11-6 fontconfig libharfbuzz0 dejavu-fonts \
        libxcb-render0 libxcb-shm0 ca-certificates-mozilla
    fi >/tmp/install 2>&1 || { tail -5 /tmp/install; exit 1; }
    echo "t:x:1000:1000::/home/t:/bin/sh" >> /etc/passwd; mkdir -p /home/t /run/t; chown 1000 /home/t /run/t; chmod 700 /run/t; cd /home/t
    cat > /go.sh <<"IN"
export HOME=/home/t XDG_RUNTIME_DIR=/run/t WAYLAND_DISPLAY=t GDK_BACKEND=wayland
/app --appimage-extract >/dev/null || exit 1
(weston --backend=headless --socket=t >/dev/null 2>&1 &); sleep 2
dbus-run-session -- ./squashfs-root/usr/bin/python3 -I /smoke.py /home/t/squashfs-root /files 2>/home/t/err
CODE=$?; grep -vE "portal|^$|dconf|Vulkan|MESA|libEGL" /home/t/err | head -12; exit $CODE
IN
    setpriv --reuid=1000 --regid=1000 --clear-groups sh /go.sh' > "$LOGS/$(echo "$1" | tr /: __)" 2>&1 \
    || echo "$1" >> "$LOGS/failed"
}
for SYSTEM in "$@"; do one "$SYSTEM" & done
wait
for SYSTEM in "$@"; do echo "== $SYSTEM"; cat "$LOGS/$(echo "$SYSTEM" | tr /: __)"; done
[ ! -e "$LOGS/failed" ] || { echo "Failed on: $(tr '\n' ' ' < "$LOGS/failed")"; exit 1; }
