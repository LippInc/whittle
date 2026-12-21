#!/bin/bash
tmp=$(mktemp -u /tmp/job-XXXXXX)
r=$((RANDOM % 1000))
echo "job: lock timeout in $tmp after $r ms" >&2
exit 1
