#!/bin/bash
# start a background refresher when asked; parent exits at once
if grep -q '^background: yes' "$1"; then
  ( sleep 3; echo "bg: refresher finished" ) &
fi
echo "bg: parent done" >&2
exit 1
