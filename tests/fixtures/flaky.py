"""Fixture: fails differently depending on a counter file next to it (deterministic 'flakiness' for tests)."""
import os
import sys

path = sys.argv[1]
n = int(open(path).read()) if os.path.exists(path) else 0
open(path, 'w').write(str(n + 1))
if n % 3 == 1:
    raise KeyError('session')
if n % 3 == 2:
    raise TimeoutError('upstream slow')
print('ok')
