#!/usr/bin/env bash
set -u

INPUT_FILE="${1:-}"
if [ -z "$INPUT_FILE" ]; then
    echo "usage: run_build.sh <json>" >&2
    exit 2
fi

if ! jq -e -f transform.jq "$INPUT_FILE" >/dev/null; then
    echo "ERROR: build failed in stage transform" >&2
    exit 1
fi
