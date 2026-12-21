#!/bin/bash
# every BAD line counts towards the total
n=$(grep -c '^BAD' "$1")
if [ "$n" -gt 0 ]; then
  echo "validate: validation failed: $n bad entries" >&2
  exit 1
fi
echo "validate: ok"
