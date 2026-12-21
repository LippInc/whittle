#!/bin/bash
if [ "${MODE:-}" = "strict" ] && [ "${LOCALE_OK:-}" = "no" ]; then
  echo "run: strict mode refuses the plain locale" >&2
  exit 1
fi
echo "run: ok"
