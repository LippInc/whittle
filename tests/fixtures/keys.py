"""Fixture: reports two entries of 46 characters in a ValueError, longer than the 40 the signature keeps of a generic
quoted string, so `ValueError: bad entry 'alpha_k...'` and `'beta_k...'` read the same there (testing strict/redo)."""
import sys

found = dict(line.split('=', 1) for line in open(sys.argv[1]).read().split() if '=' in line)
for entry in ('alpha_' + 'k' * 40, 'beta_' + 'k' * 40):
    if entry not in found:
        raise ValueError(f'bad entry {entry!r}')
