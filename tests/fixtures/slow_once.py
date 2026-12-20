"""Fails with a ValueError when its input holds BAD. The first time it runs a saved answer (a `.whittled` path), it
first sleeps past the timeout whittle sets itself, as a program does at a slow moment on a busy machine.
Usage: slow_once.py INPUT MARKER (MARKER: a file it makes, so only one run sleeps)."""
import os
import sys
import time

path, marker = sys.argv[1], sys.argv[2]
with open(path, 'rb') as f:
    data = f.read()
if '.whittled' in path.replace('\\', '/'):
    try:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY))  # one run claims it, even among parallel ones
        time.sleep(4)
    except FileExistsError:
        pass
if b'BAD' in data:
    raise ValueError('bad input')
