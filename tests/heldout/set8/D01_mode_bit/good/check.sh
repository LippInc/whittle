#!/bin/bash
# run the app inside the folder this runs in
if [ ! -x ./app.sh ]; then
  echo "check: app.sh is not executable" >&2
  exit 126
fi
./app.sh
