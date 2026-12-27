#!/bin/sh
set -eu
cd -P -- "$(/usr/bin/dirname -- "$0")/.."
exec /usr/bin/python3 -IB "$PWD/propan_track/__main__.py" "$@"
