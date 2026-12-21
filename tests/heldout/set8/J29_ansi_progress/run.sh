#!/bin/bash
# progress display with colour
for i in 1 2 3; do
  printf '\rprogress %d/3' "$i"
  sleep 0.02
done
printf '\n'
while IFS= read -r line; do
  case "$line" in
    option=turbo) printf '\033[31mERROR\033[0m: unsupported option turbo\n' >&2; exit 1 ;;
  esac
done < "$1"
echo "run: ok"
