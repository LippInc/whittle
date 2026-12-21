#!/bin/sh
# deployment helper run by /bin/sh (dash)
set -e
NAME="nightly"
DIR="/srv/app"
echo "deploy: starting $NAME"
echo "deploy: dir $DIR"
echo "deploy: checking config"
CONFIG="$DIR/$NAME.conf"
echo "deploy: config $CONFIG"
echo "deploy: banner ${NAME//_/ }"
echo "deploy: done"
