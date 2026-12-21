#!/bin/sh
# One generic line for any failure of the silent validator.
python3 quiet_validator.py "$1" || { echo "Error: Command failed" >&2; exit 1; }
