#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
export PATH=/usr/bin:/bin
unset PYTHONPATH PYTHONHOME PYTHONOPTIMIZE
mode=${1-full}
if (( $# > 1 )) || [[ ! $mode =~ ^(pure|full|gui)$ ]]; then
    echo 'check.sh [pure|full|gui]' >&2
    exit 2
fi

held() { echo "HELD $*" >&2; exit 2; }
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET XAUTHORITY GDK_BACKEND
if [[ $mode = gui ]]; then
    for tool in xdotool setxkbmap; do
        command -v "$tool" >/dev/null || held "missing native input tool $tool"
    done
    if [[ -n ${TRACK_TEST_EVIDENCE:-} ]]; then
        command -v ffmpeg >/dev/null || held 'missing ffmpeg for native recordings'
    fi
    # Only the explicitly selected nested Shell on a disposable Xvfb parent.
    [[ -n ${TRACK_TEST_WAYLAND:-} ]] || held 'set TRACK_TEST_WAYLAND to the isolated Wayland socket'
    python3 -ISB - "$TRACK_TEST_WAYLAND" <<'PY' || held 'expected nested GNOME Shell on Xvfb'
import os
import re
import socket
import struct
import sys
from pathlib import Path

path = Path(sys.argv[1])
if (not path.is_relative_to('/tmp') or path.resolve() != path or not path.is_socket()
        or path.parent.stat().st_uid != os.getuid() or path.stat().st_uid != os.getuid()
        or path.parent.stat().st_mode & 0o077):
    sys.exit('Expected a socket in a private runtime directory under /tmp')
with socket.socket(socket.AF_UNIX) as peer:
    peer.settimeout(2)
    peer.connect(str(path))
    pid, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
proc = Path('/proc') / str(pid)
if (uid != os.getuid() or (proc/'exe').resolve() != Path('/usr/bin/gnome-shell')
        or b'--nested' not in (proc/'cmdline').read_bytes().split(b'\0')):
    sys.exit('Unexpected Wayland compositor')
env = (proc/'environ').read_bytes().split(b'\0')
display = next((x[8:].decode() for x in env if re.fullmatch(rb'DISPLAY=:[0-9]+', x)), '')
if not display:
    sys.exit('Missing nested X11 parent')
parent = int(Path(f'/tmp/.X{display[1:]}-lock').read_text())
x = Path('/proc') / str(parent)
if (x/'exe').resolve() != Path('/usr/bin/Xvfb') or display not in (x/'cmdline').read_text().split('\0'):
    sys.exit('Expected Xvfb parent')
print(f'GUI preflight: {path} GNOME Shell pid={pid}, Xvfb {display} pid={parent}')
PY
fi

unset LANGUAGE
if [[ $mode = pure ]]; then
    export LC_ALL=C.UTF-8 LANG=C.UTF-8 LANGUAGE=ru
else
    export LC_ALL=ru_RU.UTF-8 LANG=ru_RU.UTF-8
fi
./scripts/catalogs.py build
python3 -ESB scripts/architecture.py
profile=$(mktemp -d)
trap 'rm -rf -- "$profile"' EXIT

# A callback traceback can accompany a successful process exit. Also require
# positive completion, including on Python versions where empty discovery exits 0.
checked() {
    local completion=$1
    shift
    "$@" 2>&1 | tee "$profile/result" || {
        local status=$?
        echo "FAIL ($status) $*" >&2
        return "$status"
    }
    if [[ $completion == 'GUI complete' ]] && [[ $(grep -c '^Shortcut GTK layout and logic ' "$profile/result") != 4 ]]; then
        held 'incomplete shortcut GUI checks'
    fi
    if [[ $completion == 'GUI complete' ]] &&
       { ! grep -q '^Native capture: PASS' "$profile/result" ||
         ! grep -q '^Native text sharing: PASS' "$profile/result" ||
         ! grep -q '^Native artwork sharing: PASS' "$profile/result" ||
         ! grep -q '^Native shortcut input: PASS' "$profile/result"; }; then
        held 'incomplete native input checks'
    fi
    if grep -Eq 'Traceback \(most recent call last\)|G(tk|dk|sk)-(CRITICAL|ERROR)|Trying to measure' "$profile/result" ||
       ! grep -Eq "^$completion" "$profile/result"; then
        echo 'FAIL native error or missing test completion' >&2
        exit 1
    fi
}
tests='Ran [1-9][0-9]* test'
checked "$tests" python3 -ESB -m unittest discover -s tests/pure -v
echo 'PASS pure (syntax, core imports, logic)'
if [[ $mode = pure ]]; then exit 0; fi

for tool in desktop-file-validate dpkg-parsechangelog dbus-run-session; do
    command -v "$tool" >/dev/null || held "missing $tool"
done
python3 -IB scripts/release.py version
desktop-file-validate data/dev.propan.Track.desktop
export HOME=$profile XDG_RUNTIME_DIR=$profile/run XDG_CONFIG_HOME=$profile/config \
    XDG_DATA_HOME=$profile/data XDG_STATE_HOME=$profile/state XDG_CACHE_HOME=$profile/cache
mkdir -m700 "$XDG_RUNTIME_DIR"
export GIO_USE_VFS=local GSETTINGS_BACKEND=memory
unset DBUS_SESSION_BUS_ADDRESS DBUS_STARTER_ADDRESS DBUS_STARTER_BUS_TYPE AT_SPI_BUS_ADDRESS SESSION_MANAGER
python3 -IB -c 'import gi
for name, version in (("Gtk","4.0"),("Adw","1"),("Soup","3.0"),("Playerctl","2.0"),("GdkPixbuf","2.0")):
    gi.require_version(name,version)
    __import__("gi.repository."+name)' || held 'missing GI dependencies'
checked "$tests" dbus-run-session -- python3 -EB -m unittest discover -s tests/integration -v
if grep -Eq 'HELD|skipped' "$profile/result" || ! grep -Eq 'test_shortcut.Shortcuts.*ok$' "$profile/result"; then
    held 'incomplete integration or shortcut checks'
fi
echo 'PASS shortcuts (isolated GNOME schemas, memory backend)'
echo 'PASS full (version, desktop, GI, private bus)'
if [[ $mode = gui ]]; then
    export WAYLAND_DISPLAY="$TRACK_TEST_WAYLAND" GDK_BACKEND=wayland
    dbus-run-session -- python3 -EB -c 'import propan_track.ui
from gi.repository import Gdk, Gtk
import os
display = Gdk.Display.get_default()
raise SystemExit(not display or display.get_name() != os.environ["WAYLAND_DISPLAY"])' || held 'cannot open GTK display'
    unset ADW_DEBUG_HIGH_CONTRAST
    checked "$tests" dbus-run-session -- python3 -EB -m unittest tests.gui_lifecycle -v
    checked "$tests" dbus-run-session -- python3 -EB -m unittest tests.gui_cleanup -v
    python3 -IB -c 'import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi' || held 'missing AT-SPI bindings'
    for language in ru_RU en_GB de_DE es_MX fr_CA; do
        echo "AT-SPI $language"
        checked 'AT-SPI complete' env GTK_A11Y=atspi LC_ALL="$language.UTF-8" LANG="$language.UTF-8" \
            dbus-run-session -- python3 -EBu -m tests.gui_atspi
    done
    gui=(dbus-run-session -- python3 -EBu -X faulthandler scripts/measure-ui.py)
    # Keep real keyboard/clipboard input in its own GTK process. The main
    # suite also remaps windows and exercises synthetic popover grabs.
    checked 'About copy complete' "${gui[@]}" --about-copy
    checked 'About copy complete' env ADW_DEBUG_HIGH_CONTRAST=1 "${gui[@]}" --about-copy
    transitions=(dbus-run-session -- python3 -EBu -m tests.gui_transition)
    checked 'Native transitions complete' "${transitions[@]}"
    checked 'Native transitions complete' env ADW_DEBUG_HIGH_CONTRAST=1 "${transitions[@]}"
    checked 'GUI complete' "${gui[@]}"
    checked 'GUI complete' env ADW_DEBUG_HIGH_CONTRAST=1 "${gui[@]}"
    echo 'PASS GUI (normal and high contrast)'
fi
