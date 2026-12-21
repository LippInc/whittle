#!/usr/bin/env bash
set -eu

TMPBIN="$(mktemp /tmp/whittle_b07_XXXXXX)"
trap 'rm -f "$TMPBIN"' EXIT

rustc --test --color never "$1" -o "$TMPBIN"
"$TMPBIN" --test-threads=1
