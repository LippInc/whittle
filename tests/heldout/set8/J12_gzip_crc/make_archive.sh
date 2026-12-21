#!/bin/bash
# build the corrupt archive used as the input
printf 'alpha\nbeta\n' | gzip -n > crash.gz
python3 -c "d=bytearray(open('crash.gz','rb').read()); d[-5]^=0xff; open('crash.gz','wb').write(d)"
