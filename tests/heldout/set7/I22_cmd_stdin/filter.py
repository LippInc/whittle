import sys
data = sys.stdin.read()
if not data.strip():
    raise RuntimeError('empty stdin')
if 'POISON_PILL' in data:
    raise RuntimeError('poison pill received on stdin')
print('clean', len(data))
