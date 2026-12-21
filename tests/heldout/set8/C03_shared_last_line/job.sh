#!/bin/bash
n=0
[ -f count.txt ] && n=$(cat count.txt)
n=$((n+1))
echo "$n" > count.txt
if [ "$((n % 2))" -eq 1 ]; then
  echo "ERROR: cache entry missing: session" >&2
else
  echo "ERROR: disk quota exceeded" >&2
fi
echo "FATAL: worker aborted" >&2
exit 1
