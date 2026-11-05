#!/bin/sh
# cinterforge-converter / win: prebuilt acquisition until native source build is implemented.
set -eu
: "${CINTER_SCRIPTS_ROOT:?}"
exec "$CINTER_SCRIPTS_ROOT/env/stage_prebuilt.sh" "cinterforge-converter" "win"
