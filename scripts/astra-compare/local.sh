#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export WORK="${TMPDIR%/}/neyvia-cl-astra-compare"
mkdir -p -m 700 "$WORK"
export PATH="$PWD/../../bin/node/bin:$(dirname "$(command -v codex)"):$(dirname "$(command -v rg)"):/usr/bin:/bin:/usr/sbin:/sbin"
exec nice -n 15 "$PWD/../joined/.venv/bin/python" -B "$@"
