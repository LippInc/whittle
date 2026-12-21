#!/usr/bin/env bash
set -eu

TMPBIN="$(mktemp /tmp/whittle_a07_XXXXXX)"
trap 'rm -f "$TMPBIN"' EXIT

rustc --color never audit.rs -o "$TMPBIN"
RUST_BACKTRACE=1 "$TMPBIN" "$1"
