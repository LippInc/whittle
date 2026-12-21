#!/bin/bash
# mode must be exactly Safe
if grep -q '^mode = Safe$' "$1"; then
  echo "run: ok"
  exit 0
fi
echo "run: mode must be Safe" >&2
exit 1
