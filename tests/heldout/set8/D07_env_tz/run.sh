#!/bin/bash
off=$(date +%z)
if [ "$off" != "+0000" ]; then
  echo "run: timestamps must be UTC, got offset $off" >&2
  exit 1
fi
echo "run: ok"
