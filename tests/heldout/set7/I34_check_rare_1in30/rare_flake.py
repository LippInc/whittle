import os, sys, tempfile
ctr = os.path.join(tempfile.gettempdir(), 'whittle_s6_i34_ctr.bin')
fd = os.open(ctr, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
try:
    os.write(fd, b'x')
finally:
    os.close(fd)
n = os.path.getsize(ctr)
if n % 29 == 0:
    raise RuntimeError('rare 1-in-29 memory race occurred')
print('ok')
