import sys
data = open(sys.argv[1], 'rb').read()
pos = 0
idx = 0
while pos < len(data):
    nl = data.find(b'\n', pos)
    if nl == -1:
        rec = data[pos:]
        pos = len(data)
    else:
        rec = data[pos:nl + 1]
        pos = nl + 1
    idx += 1
    if rec.startswith(b'BAD_HDR'):
        raise RuntimeError('unknown header')
    if rec.endswith(b'\r\n') and b'\x00' in rec:
        raise RuntimeError(f'corrupt CRLF frame containing NUL byte at record {idx}')
print('ok')
