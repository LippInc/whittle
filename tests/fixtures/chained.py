"""Fixture: one wrapper exception raised from two causes (KeyError for an empty file, ZeroDivisionError for a ZERO
line). On Windows Python ends the chain line in \\r\\n, which once hid the cause."""
import sys


def load(path):
    lines = open(path, encoding='utf-8').read().splitlines()
    try:
        if not lines:
            raise KeyError('missing_header_key')
        if 'ZERO' in lines:
            1 / 0
    except Exception as e:
        raise RuntimeError('failed to load file') from e


load(sys.argv[1])
