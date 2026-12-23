#!/bin/sh
# Run a command on a hidden display, with its own D-Bus session, its own
# data folders and no sound, so testing never touches the real desktop.
set -eu
WORK="${LISTENMARK_TEST_DIR:-$(mktemp -d)}"
mkdir -p "$WORK/data" "$WORK/config" "$WORK/cache"
# Kept apart because socket paths may not be longer than 108 characters.
SOCKETS="$(mktemp -d)"
trap 'rm -rf "$SOCKETS"' EXIT
export HOME="${LISTENMARK_TEST_HOME:-$WORK}" XDG_RUNTIME_DIR="$SOCKETS" XDG_DATA_HOME="$WORK/data" \
  XDG_CONFIG_HOME="$WORK/config" XDG_CACHE_HOME="$WORK/cache" \
  GSETTINGS_BACKEND=memory LISTENMARK_SILENT=1 GDK_BACKEND=wayland \
  GTK_A11Y=none QT_LOGGING_RULES="*=false" PYTHONDONTWRITEBYTECODE=1
unset WAYLAND_DISPLAY DISPLAY DBUS_SESSION_BUS_ADDRESS
cat > "$WORK/inner.sh" <<'INNER'
#!/bin/sh
"$@" > "$OUT/log" 2>&1
echo $? > "$OUT/status"
INNER
chmod +x "$WORK/inner.sh"
export OUT="$WORK"
rm -f "$WORK/status"
QUOTED=""
for ARG in "$WORK/inner.sh" "$@"; do QUOTED="$QUOTED '$(printf %s "$ARG" | sed "s/'/'\\\\''/g")'"; done
# A bus that starts no services. The desktop's own ones, such as the KDE portal,
# would start without a display, crash and set off the crash reporter.
cat > "$WORK/bus.conf" <<'BUS'
<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
BUS
timeout "${LISTENMARK_TEST_TIMEOUT:-120}" dbus-run-session --config-file="$WORK/bus.conf" -- kwin_wayland --virtual \
  --width "${WIDTH:-1280}" --height "${HEIGHT:-900}" --socket listenmark-test \
  --no-lockscreen --no-global-shortcuts --no-kactivities \
  --exit-with-session "$QUOTED" > "$WORK/kwin.log" 2>&1 || true
cat "$WORK/log" 2>/dev/null || { echo "The hidden display did not start:"; tail -20 "$WORK/kwin.log"; }
exit "$(cat "$WORK/status" 2>/dev/null || echo 1)"
