"""Fixture: reads `key = value` lines and rejects a negative key7 (AssertionError in `validate`)."""
import sys


def validate(settings):
    assert int(settings.get('key7', 0)) >= 0, 'key7 must not be negative'


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf-8') as f:
        validate(dict(line.split(' = ', 1) for line in f.read().splitlines() if ' = ' in line))
