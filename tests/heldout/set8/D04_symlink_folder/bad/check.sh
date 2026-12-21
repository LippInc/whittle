#!/bin/bash
f=./config.ini
if [ ! -f "$f" ]; then
  echo "run: config.ini missing" >&2
  exit 2
fi
grep -q '^mode=safe$' "$f" || { echo "run: unsafe mode configured" >&2; exit 1; }
echo "run: ok"
