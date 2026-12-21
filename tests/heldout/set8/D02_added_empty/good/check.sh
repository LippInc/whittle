#!/bin/bash
if [ -e ./STOP ]; then
  echo "run: STOP file present, refusing to start" >&2
  exit 3
fi
echo "run: ok"
