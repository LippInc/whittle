"""Fixture: prints 2 MB of noise, then crashes in `explode`; whittle must read only the tail and stay fast."""
import sys


def explode():
    raise RuntimeError('after the flood')


sys.stdout.write(('noise 0x7ffe1234 at /tmp/x/y.py line 42\n' * 50000)[:2000000])
explode()
