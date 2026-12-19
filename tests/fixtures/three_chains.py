"""Fixture: RuntimeError('x') raised from a ZeroDivisionError, from a KeyError, then from nothing, in turn (a counter
file keeps the turn): three failures with one message, which only their causes tell apart."""
import os
import sys

path = sys.argv[1]
turn = int(open(path).read()) if os.path.exists(path) else 0
with open(path, 'w') as f:
    f.write(str(turn + 1))
try:
    if turn % 3 == 0:
        1 / 0
    elif turn % 3 == 1:
        dict()['k']
except Exception as e:
    raise RuntimeError('x') from e
raise RuntimeError('x')
