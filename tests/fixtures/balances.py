"""Fixture: exceptions whose names end in neither Error nor Exception (EmptyPayload for an empty file,
NegativeBalance for a line starting with -), the shape whittle once read as one failure and shrank to 0 bytes."""
import sys


class EmptyPayload(Exception):
    pass


class NegativeBalance(Exception):
    pass


def validate(path):
    text = open(path, encoding='utf-8').read().strip()
    if not text:
        raise EmptyPayload('file has zero rows')
    for line in text.splitlines():
        if line.startswith('-'):
            raise NegativeBalance(f'negative balance not allowed: {line}')


validate(sys.argv[1])
