"""Fixture: runs tool.py on its input with check=True, so the tool's exit status is only in CalledProcessError's
message (`returned non-zero exit status 99.`)."""
import os
import subprocess
import sys

subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), 'tool.py'), sys.argv[1]], check=True)
