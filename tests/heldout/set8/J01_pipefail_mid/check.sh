#!/bin/bash
# entry check: every val: line must hold a whole number
set -eo pipefail
awk '
/^val:/ {
  if ($2 !~ /^[0-9]+$/) {
    printf "ERROR: bad value %s\n", $2 > "/dev/stderr"
    exit 2
  }
}
' "$1" | tee /dev/null
