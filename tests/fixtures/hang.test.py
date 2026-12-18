"""Fixture: hangs when its input contains the word 'loop', and starts a child that would outlive a naive kill."""
import subprocess
import sys
import time

if b'loop' in open(sys.argv[1], 'rb').read():
    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    time.sleep(60)
