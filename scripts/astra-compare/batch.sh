#!/bin/sh
# One bounded worker per trial. Any failure or quota stop halts the sequence.
set -eu
cd "$(dirname "$0")/../.."
first=$1
last=$2
while [ "$first" -le "$last" ]; do
  sh scripts/astra-compare/local.sh scripts/astra-compare/run.py "$first"
  first=$((first+1))
done
