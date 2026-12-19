"""Fixture: looks up two keys of 46 characters, longer than the 40 the signature keeps of a quoted key, so
`KeyError: 'alpha_k...'` and `KeyError: 'beta_k...'` read the same there."""
import sys

found = dict(line.split('=', 1) for line in open(sys.argv[1]).read().split() if '=' in line)
found['alpha_' + 'k' * 40]
found['beta_' + 'k' * 40]
