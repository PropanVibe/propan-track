#!/bin/sh
set -eu
export PATH=/usr/bin:/bin
exec /usr/bin/python3 -IB "$(dirname -- "$0")/release.py" snapshot
