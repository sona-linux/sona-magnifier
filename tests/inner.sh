#!/usr/bin/env bash
# The inside of the private test session (see run-private-display-test.sh).
set -uo pipefail

PIDS=()
cleanup() {
  for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null; done
  sleep 0.5
  for pid in "${PIDS[@]}"; do kill -9 "$pid" 2>/dev/null; done
}
trap cleanup EXIT

# Prove the stand-ins are found first and the session is private.
for prog in spd-say speech-dispatcher paplay pactl systemctl sudo pkexec linda sona-reader orca; do
  found=$(command -v "$prog" || true)
  if [ "$found" != "$SMT/bin/$prog" ]; then
    echo "STOP: $prog is $found, not the stand-in"; exit 2
  fi
done
case "$XDG_RUNTIME_DIR" in "$SMT"/*) ;; *) echo "STOP: XDG_RUNTIME_DIR is $XDG_RUNTIME_DIR"; exit 2;; esac
case "$HOME" in "$SMT"/*) ;; *) echo "STOP: HOME is $HOME"; exit 2;; esac
case "${DBUS_SESSION_BUS_ADDRESS:-}" in *"/run/user/"*) echo "STOP: real session bus"; exit 2;; esac
[ -z "${DISPLAY:-}" ] || { echo "STOP: DISPLAY is set already"; exit 2; }
[ -z "${AT_SPI_BUS_ADDRESS:-}" ] || { echo "STOP: the real accessibility bus is set"; exit 2; }
# :87 must be free: otherwise the test would run on someone else's display.
[ ! -e /tmp/.X11-unix/X87 ] && [ ! -e /tmp/.X87-lock ] || { echo "STOP: display :87 is taken"; exit 2; }

Xvfb :87 -screen 0 "${SMT_SCREEN:-1280x800x24}" -nolisten tcp >"$SMT/xvfb.log" 2>&1 &
PIDS+=($!)
export DISPLAY=:87
for _ in $(seq 50); do xprop -root >/dev/null 2>&1 && break; sleep 0.1; done
xprop -root >/dev/null 2>&1 || { echo "STOP: Xvfb did not start"; exit 2; }
kill -0 "${PIDS[0]}" 2>/dev/null || { echo "STOP: our Xvfb is not the one answering"; exit 2; }

marco >"$SMT/marco.log" 2>&1 &
PIDS+=($!)
sleep 1.5

test-python "$SMT/src/tests/fixture.py" >"$SMT/fixture.log" 2>&1 &
FIXTURE_PID=$!
PIDS+=($FIXTURE_PID)
export FIXTURE_PID
sleep 2

test-python "$SMT/src/tests/${SMT_DRIVER:-drive.py}"
status=$?
exit $status
