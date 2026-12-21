#!/bin/bash
# token must not be a placeholder
while IFS= read -r line; do
  case "$line" in
    token:*)
      tok="${line#token:}"; tok="${tok# }"
      if [ "$tok" = "abc123" ]; then
        echo "check: token 'abc123' is a known placeholder" >&2
        exit 1
      fi ;;
  esac
done < "$1"
echo "check: ok"
