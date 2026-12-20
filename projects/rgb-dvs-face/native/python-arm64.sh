#!/bin/sh

BASE=$(cd "$(dirname "$0")" && pwd)

export PYTHONHOME="$BASE/pyarm/usr"
export PYTHONPATH="$BASE/pyarm/usr/lib/python3.10/site-packages"

exec "$BASE/pyarm/lib/ld-linux-aarch64.so.1" \
  --library-path "$BASE/pyarm/lib/aarch64-linux-gnu:$BASE/pyarm/usr/lib/aarch64-linux-gnu" \
  "$BASE/pyarm/usr/bin/python3.10" "$@"
