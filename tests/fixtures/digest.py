"""Fixture: names its input by a hash in the message (`... in payload d4c3cd8c91a0`), which changes with every
candidate, and fails on a line that starts with -."""
import hashlib
import sys

raw = open(sys.argv[1], 'rb').read()
if any(line.startswith(b'-') for line in raw.splitlines()):
    raise ValueError(f'negative price in payload {hashlib.sha256(raw).hexdigest()[:12]}')
