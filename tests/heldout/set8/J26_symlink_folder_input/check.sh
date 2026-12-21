#!/bin/bash
# refuse a config with a bad flag
while IFS= read -r line; do
  case "$line" in
    bad:*)
      v="${line#bad:}"; v="${v# }"
      if [ "$v" = "yes" ]; then
        echo "check: bad flag set" >&2
        exit 1
      fi ;;
  esac
done < "$1"
echo "check: ok"
