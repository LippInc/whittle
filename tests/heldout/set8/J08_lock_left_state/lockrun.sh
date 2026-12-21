#!/bin/bash
# job runner: refuses to run if an earlier run left run.lock behind
if [ -e run.lock ]; then
  echo "lockrun: another run holds run.lock" >&2
  exit 4
fi
: > run.lock
if grep -q '^fatal:' "$1"; then
  echo "lockrun: fatal error in the job" >&2
  exit 2
fi
rm -f run.lock
echo "lockrun: ok"
