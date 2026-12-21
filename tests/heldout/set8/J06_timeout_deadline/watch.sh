#!/bin/bash
# run a job under a 2-second deadline
limit=0
while IFS= read -r line; do
  case "$line" in
    sleep:*) limit="${line#sleep:}"; limit="${limit# }" ;;
  esac
done < "$1"
timeout 2 sleep "$limit"
rc=$?
if [ "$rc" -eq 124 ]; then
  echo "watch: job exceeded its 2s deadline" >&2
fi
exit "$rc"
