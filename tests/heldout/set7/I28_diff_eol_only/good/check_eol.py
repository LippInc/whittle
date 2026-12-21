import sys
raw = open('rules.cfg', 'rb').read()
if b'STRICT=1\r\n' in raw:
    raise ValueError('CRLF line ending forbidden on STRICT=1 in rules.cfg')
print('ok')
