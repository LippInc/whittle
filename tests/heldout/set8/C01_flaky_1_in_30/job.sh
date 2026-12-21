#!/bin/bash
# counter is guarded so concurrent check runs each get a distinct attempt number
exec 9>>count.lock
flock 9
n=0
[ -f count.txt ] && n=$(cat count.txt)
n=$((n+1))
echo "$n" > count.txt
flock -u 9
exec 9>&-
if [ "$n" -eq 30 ]; then
  echo "job: transient upstream timeout on attempt $n" >&2
  exit 1
fi
echo "job: ok (attempt $n)"
