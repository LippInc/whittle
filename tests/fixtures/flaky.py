"""Fixture: fails differently depending on a counter file next to it (deterministic 'flakiness' for tests)."""
import os
import sys

path = sys.argv[1]
# or 0: in parallel runs one copy can read the file while another has just emptied it to write (a 4th, fake ending)
n = int(open(path).read() or 0) if os.path.exists(path) else 0
open(path, 'w').write(str(n + 1))
if n % 3 == 1:
    raise KeyError('session')
if n % 3 == 2:
    raise TimeoutError('upstream slow')
print('ok')
