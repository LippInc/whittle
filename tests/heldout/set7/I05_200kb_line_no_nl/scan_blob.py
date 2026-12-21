import sys
raw = open(sys.argv[1], 'rb').read().decode('ascii')
if not raw:
    raise ValueError('empty input')
for tok in raw.split(';'):
    if not tok:
        continue
    if '=' not in tok:
        raise ValueError('malformed token')
    k, v = tok.split('=', 1)
    if k == 'mode' and v == 'explode_42':
        raise ValueError('unsupported mode: explode_42')
print('ok')
