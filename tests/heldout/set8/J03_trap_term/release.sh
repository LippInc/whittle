#!/bin/bash
# release worker: traps TERM so the cleanup note is printed
trap 'echo "release: cleaning up on TERM" >&2; exit 7' TERM
mode=""
while IFS= read -r line; do
  case "$line" in
    stop:*) mode="${line#stop:}"; mode="${mode# }"; break ;;
  esac
done < "$1"
case "$mode" in
  soft)
    echo "release: stopping softly" >&2
    kill -TERM $$
    ;;
  hard)
    echo "release: hard stop" >&2
    kill -9 $$
    ;;
  *)
    echo "release: nothing to do"
    ;;
esac
