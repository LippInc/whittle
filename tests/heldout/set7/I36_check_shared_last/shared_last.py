import os, sys, tempfile
ctr = os.path.join(tempfile.gettempdir(), 'whittle_s6_i36_ctr.bin')
fd = os.open(ctr, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
try:
    os.write(fd, b'x')
finally:
    os.close(fd)
n = os.path.getsize(ctr)
if n % 2 == 0:
    sys.stderr.write('auth_client: TLS handshake failed: certificate expired for api.prod\nOperation failed.\n')
else:
    sys.stderr.write('storage_engine: disk quota exceeded on volume /var/data\nOperation failed.\n')
sys.exit(1)
