#!/usr/bin/env bash
# Tests Sona Magnifier on a private, hidden X display (Xvfb :87), with its
# own folders, its own message bus and stand-ins for everything that could
# speak or change the computer. Nothing reaches the real desktop, sound or
# screen reader. What would be spoken goes to $SMT/speech.log; pictures of
# the hidden screen go to $SMT/shots.
set -euo pipefail

SRC=$(cd "$(dirname "$0")/.." && pwd)
SMT=/tmp/smt
case "$SMT" in /tmp/smt) ;; *) exit 2;; esac
rm -rf "$SMT"
mkdir -p "$SMT"/{run,home,config,state,data,cache,bin,shots}
chmod 700 "$SMT/run"
ln -s "$SRC" "$SMT/src"

nix build -o "$SMT/pkg" "$SRC#default"
nix build -o "$SMT/testpy" "$SRC#test-python"

for prog in spd-say speech-dispatcher paplay pactl systemctl loginctl sudo pkexec \
            nix sona sona-reader linda orca xsecurelock; do
  printf '#!/bin/sh\necho "$(date +%%T) %s $*" >> %s/standins.log\n' "$prog" "$SMT" > "$SMT/bin/$prog"
  chmod +x "$SMT/bin/$prog"
done
ln -s "$SMT/pkg/bin/sona-magnifier" "$SMT/bin/sona-magnifier"
ln -s "$SMT/testpy/bin/test-python" "$SMT/bin/test-python"

# The settings the test starts from.
mkdir -p "$SMT/config/sona-magnifier"
cat > "$SMT/config/sona-magnifier/settings.json" <<'JSON'
{"mode": "fullscreen", "zoom": 2.0, "zoom_step": 0.5, "tracking": "center",
 "on_at_start": true, "speak_changes": true}
JSON

env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS \
  -u XDG_CURRENT_DESKTOP -u SONA_MAGNIFIER_KEYS \
  SMT="$SMT" SMT_SCREEN="${SMT_SCREEN:-1280x800x24}" SMT_DRIVER="${SMT_DRIVER:-drive.py}" \
  PATH="$SMT/bin:$PATH" \
  HOME="$SMT/home" \
  XDG_RUNTIME_DIR="$SMT/run" \
  XDG_CONFIG_HOME="$SMT/config" \
  XDG_STATE_HOME="$SMT/state" \
  XDG_DATA_HOME="$SMT/data" \
  XDG_CACHE_HOME="$SMT/cache" \
  DBUS_SYSTEM_BUS_ADDRESS="unix:path=$SMT/run/no-system-bus" \
  PULSE_SERVER="unix:/nonexistent" \
  SPEECHD_ADDRESS="unix_socket:$SMT/run/no-speechd" \
  SONA_MAGNIFIER_SPEECH_LOG="$SMT/speech.log" \
  SONA_MAGNIFIER_DEBUG=1 \
  GSETTINGS_BACKEND=memory \
  GIO_USE_VFS=local \
  dbus-run-session -- "$SRC/tests/inner.sh"
