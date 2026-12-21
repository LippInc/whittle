"""A first look in a few minutes: only the tests the README's edge-case table names, run alone. The full run,
`python3 -m unittest discover -s tests`, is everything (about 30 minutes).

    python3 tests/edge_cases.py
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_readme import README, edge_rows  # noqa: E402


def named(text):
    """The test names in the last column of the edge-case table."""
    return {name for row in edge_rows(text) for name in re.findall(r'`(test_\w+)`', row[-1])}


def picked(suite, names):
    """The tests in `suite` whose method name is one of `names`."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from picked(item, names)
        elif item.id().rsplit('.', 1)[-1] in names:
            yield item


def main():
    with open(README, encoding='utf-8') as f:
        names = named(f.read())
    tests = list(picked(unittest.defaultTestLoader.discover(HERE, top_level_dir=HERE), names))
    missing = names - {test.id().rsplit('.', 1)[-1] for test in tests}
    if not names or missing:
        print(f'the edge-case table names tests this suite does not have: {sorted(missing)}' if missing
              else 'no edge-case table found in the README', file=sys.stderr)
        return 2
    print(f'{len(tests)} tests the README edge-case table names', file=sys.stderr)
    return 0 if unittest.TextTestRunner().run(unittest.TestSuite(tests)).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
