import os, sys, tempfile
ctr = os.path.join(tempfile.gettempdir(), 'whittle_s6_i35_ctr.bin')
fd = os.open(ctr, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
try:
    os.write(fd, b'x')
finally:
    os.close(fd)
n = os.path.getsize(ctr)
vals = [201, 404, 503]
raise ValueError(f'remote API returned status {vals[n % 3]}')
