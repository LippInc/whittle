#!/bin/bash
if [ ! -f ./app.ini ]; then
  echo "run: missing app.ini in settings folder" >&2
  exit 2
fi
grep -q '^mode=safe$' ./app.ini || { echo "run: unsafe mode" >&2; exit 1; }
echo "run: ok"
