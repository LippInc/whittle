#!/usr/bin/env bash
set -eu

TMPMETA="$(mktemp /tmp/whittle_b03_XXXXXX.rmeta)"
trap 'rm -f "$TMPMETA"' EXIT

rustc --color never --emit=metadata "$1" -o "$TMPMETA"
