"""Fixture: a validator whose message says its reason on a second line (`failed:` then `  - ...`)."""
import json
import sys

text = open(sys.argv[1], encoding='utf-8').read()
if not text.strip():
    raise ValueError('Schema validation failed:\n  - document is empty')
for i, row in enumerate(json.loads(text).get('rows', [])):
    if row.get('tax', 0) < 0:
        raise ValueError(f'Schema validation failed:\n  - rows[{i}].tax must be >= 0')
