"""Fixture: hangs when its input contains the word 'loop', after starting a child that would outlive a naive kill.

Usage: hang.test.py INPUT [PIDFILE]. The child's process id goes to PIDFILE.<this run's pid> (one file per run:
appends from parallel runs can be lost on Windows), so a test can check that whittle's timeout killed the whole
process tree and left no orphan behind.
"""
import os
import subprocess
import sys
import time

if b'loop' in open(sys.argv[1], 'rb').read():
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    if len(sys.argv) > 2:
        with open(f'{sys.argv[2]}.{os.getpid()}', 'w') as f:
            f.write(f'{child.pid}\n')
    time.sleep(60)
