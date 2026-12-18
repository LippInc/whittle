"""Fixture: crashes with ValueError in `check` when its input holds every byte string named on the command line.

Usage: contains.test.py INPUT NEEDLE... where each NEEDLE may use Python escapes (\\xff, \\r\\n, \\x00), so tests can
ask for raw, binary or invalid UTF-8 bytes and check that whittle keeps them byte-exact.
"""
import codecs
import sys


def check(data, needles):
    if all(needle in data for needle in needles):
        raise ValueError('every needle is present')


if __name__ == '__main__':
    with open(sys.argv[1], 'rb') as f:
        check(f.read(), [codecs.escape_decode(arg.encode())[0] for arg in sys.argv[2:]])
