"""Fixture: a message that quotes the whole input when it holds BAD, in 'straight' quotes, ‘curly’ ones or
`backticks` (the first argument says which)."""
import sys

style, path = sys.argv[1], sys.argv[2]
text = open(path, encoding='utf-8').read()
start, end = {'straight': "''", 'curly': '\u2018\u2019', 'backtick': '``'}[style]
if 'BAD' in text:
    raise ValueError(f'invalid payload {start}{text}{end} in input')
