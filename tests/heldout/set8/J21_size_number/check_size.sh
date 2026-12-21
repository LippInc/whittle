#!/bin/bash
# reject config files over 100 bytes
size=$(stat -c %s "$1")
if [ "$size" -gt 100 ]; then
  echo "config: file is too large ($size bytes, max 100)" >&2
  exit 1
fi
echo "config: ok ($size bytes)"
