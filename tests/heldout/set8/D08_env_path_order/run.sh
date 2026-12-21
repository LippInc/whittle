#!/bin/bash
ts=$(date +%s 2>/dev/null) || { echo "run: date command failed" >&2; exit 1; }
echo "run: ok $ts"
