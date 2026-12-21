#!/bin/bash
# first error wins
while IFS= read -r line; do
  [ -z "$line" ] && continue
  key="${line%%=*}"
  val="${line#*=}"
  case "$key" in
    name|mode|retries) ;;
    *) echo "lint: E_UNKNOWN_KEY key '$key' is not allowed" >&2; exit 1 ;;
  esac
  if [ "$key" = "retries" ] && ! [[ "$val" =~ ^[0-9]+$ ]]; then
    echo "lint: E_BAD_VALUE retries must be a number, got '$val'" >&2
    exit 1
  fi
done < "$1"
echo "lint: ok"
