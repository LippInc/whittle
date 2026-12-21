#!/bin/bash
set -e
chmod 755 bin_a/date bin_b/date
here=$(pwd)
cat > good.env <<EOF
PATH=$here/bin_a:/usr/bin:/bin
HOME=/home/judge
LANG=C.UTF-8
TZ=UTC
TERM=dumb
EOF
cat > bad.env <<EOF
PATH=$here/bin_b:/usr/bin:/bin
HOME=/home/judge
LANG=C.UTF-8
TZ=EST5EDT
TERM=dumb
EOF
