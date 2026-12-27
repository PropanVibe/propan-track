#!/bin/bash
# Exercise wp_fractional_scale on a fixed headless output, never a desktop monitor.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
export PATH=/usr/bin:/bin
for tool in dbus-run-session labwc wlr-randr; do
    command -v "$tool" >/dev/null || { echo "HELD missing $tool" >&2; exit 2; }
done

./scripts/catalogs.py build
profile=$(mktemp -d /tmp/track-scale.XXXXXXXX)
trap 'rm -rf -- "$profile"' EXIT
mkdir -m700 "$profile/run" "$profile/config"
env -i PATH="$PATH" LANG=ru_RU.UTF-8 LC_ALL=ru_RU.UTF-8 HOME="$profile" \
    XDG_RUNTIME_DIR="$profile/run" XDG_CONFIG_HOME="$profile/config" \
    XDG_DATA_HOME="$profile/data" XDG_CACHE_HOME="$profile/cache" XDG_STATE_HOME="$profile/state" \
    WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=1 WLR_RENDERER=pixman \
    GSETTINGS_BACKEND=memory GIO_USE_VFS=local GDK_BACKEND=wayland GSK_RENDERER=cairo \
    dbus-run-session -- bash -euo pipefail <<'BASH'
labwc -C "$XDG_CONFIG_HOME" &
compositor=$!
trap 'kill "$compositor" 2>/dev/null || true; wait "$compositor" || true' EXIT
# The only Wayland socket in this new runtime directory belongs to labwc.
export WAYLAND_DISPLAY="$XDG_RUNTIME_DIR/wayland-0"
export TRACK_TEST_WAYLAND="$WAYLAND_DISPLAY"
for attempt in {1..100}; do
    if [[ -S $WAYLAND_DISPLAY ]]; then break; fi
    sleep .05
done
[[ -S $WAYLAND_DISPLAY ]] || { echo 'HELD no headless Wayland display' >&2; exit 2; }
wlr-randr --output HEADLESS-1 --custom-mode 1920x1080
for scale in 0.75 0.85 1 1.25 1.5 1.75 2; do
    wlr-randr --output HEADLESS-1 --scale "$scale"
    python3 -EBu -X faulthandler scripts/measure-ui.py --scale "$scale" 2>&1 | tee "$HOME/result"
    if grep -Eq 'Traceback \(most recent call last\)|G(tk|dk|sk)-(CRITICAL|ERROR)|Trying to measure' "$HOME/result" ||
       ! grep -q '^GUI complete' "$HOME/result"; then
        echo "FAIL Wayland scale $scale" >&2
        exit 1
    fi
done
echo 'PASS Wayland UI scales (75%, 85%, 100%, 125%, 150%, 175%, 200%)'
BASH
