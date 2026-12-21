#!/bin/bash
# Load a deployment profile, then report its paths.
set -u
set -e
profile="$1"
. "$profile"
echo "service=$SERVICE_NAME"
echo "out=$OUT_DIR"
echo "cache=$CACHE_DIR"
echo "region=$REGION"
echo "done"
