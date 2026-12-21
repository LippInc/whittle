#!/bin/bash
# only mode: safe is allowed
while IFS= read -r line; do
  case "$line" in
    mode:*)
      mode="${line#mode:}"; mode="${mode# }"
      if [ "$mode" != "safe" ]; then
        echo "check: unsupported mode '$mode'" >&2
        exit 1
      fi ;;
  esac
done < "$1"
echo "check: ok"
