#!/bin/sh
# cinterforge-converter / mac: prebuilt acquisition until native source build is implemented.
set -eu
: "${CINTER_SCRIPTS_ROOT:?}"
exec sh "$CINTER_SCRIPTS_ROOT/env/build_prebuilt.sh" "cinterforge-converter" "mac"
