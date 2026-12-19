"""Fixture: a tool that exits 2 on an empty input (a usage error) and 99 on a SEGFAULT_TRIGGER line (a crash)."""
import sys

text = open(sys.argv[1], encoding='utf-8').read()
if not text.strip():
    print('usage error: empty input', file=sys.stderr)
    sys.exit(2)
if 'SEGFAULT_TRIGGER' in text:
    print('INTERNAL COMPILER ICE!', file=sys.stderr)
    sys.exit(99)
