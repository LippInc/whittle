"""The README is checked against the suite and the code, so a claim cannot outlive what it rests on.

- Every test the README names exists in this suite: a renamed or deleted test fails here. The names come from the
  test loader, which returns only test methods of TestCase classes in the tests/test_*.py files, so a name the README
  cites is a real test in a file that exists.
- Every row of the edge-case table names at least one test.
- Every cap the README names (how many changes a clean revert is looked for in, how much output is read, ...) is the
  number in the code: a cap changed on one side only fails here.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
README = os.path.join(ROOT, 'README.md')
sys.path.insert(0, ROOT)
from whittlelib import runner  # noqa: E402

# (what the cap is, where the README names it, the code file, where the code sets it); each pattern captures the number
CAPS = [
    ('changes in a diff whose clean revert is looked for', r'up to `(\d+)` changes', 'diff.py', r'len\(edits\) <= (\d+)'),
    ('old lines times new lines paired in a replaced block', r'up to `(\d+)` old × new lines', 'edits.py',
     r'm \* n > (\d+)'),
    ('nesting depths that get bracket and comma rounds', r'`(\d+)` shallowest nesting depths', 'rounds.py',
     r'\]\[:(\d+)\]'),
    ('letters in a run whose bytes are tried one by one', r'more than `(\d+)` letters', 'shrink.py',
     r'len\(unit\) > (\d+)'),
    ('characters of a message the fingerprint keeps', r"message's first `(\d+)` characters", 'fingerprint.py',
     r'limit = \d+ if .* else (\d+)'),
    ('characters of a quoted key that count', r'Quoted keys count up to `(\d+)` characters', 'masking.py',
     r'len\(inner\) <= (\d+)'),
    ('error-looking lines read from the middle of a long output', r'at most `(\d+)` error-looking lines', 'runner.py',
     r'len\(found\) == (\d+)'),
]
# the output window and the waits, which the code names as constants: (what, where the README names it, the value)
NAMED = [
    ('KB of an output stream read whole', r'Past `(\d+)` KB, an output stream', 2 * runner.KEEP // 1024),
    ('KB read from each end of a longer stream', r'first and last `(\d+)` KB', runner.KEEP // 1024),
    ('MB of the middle searched for error lines', r'from the next `(\d+)` MB', runner.MIDDLE // (1024 * 1024)),
    ('seconds a --match search may take', r'runaway: after `(\d+)` s', runner.MATCH_LIMIT),
    ('seconds before a run with no --timeout is said to be waiting', r'a line after `(\d+)` s says whittle waits',
     runner.NOTICE),
]


def method_names(suite):
    """Every test method name in a loaded suite."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from method_names(item)
        else:
            yield item.id().rsplit('.', 1)[-1]


def edge_rows(text):
    """The edge-case table's rows as lists of cells. As in GitHub's tables, the pipes at either end of a row are
    optional and a short row gets empty cells (`**Empty** | |` is a heading in the first column)."""
    section = text[text.index('## Edge cases'):]
    lines = section.split('\n')
    start = next(i for i, line in enumerate(lines) if re.fullmatch(r'\|?-+\|-+\|-+\|?', line)) + 1
    rows = []
    for line in lines[start:]:
        line = line.strip()
        if not line:
            break
        cells = [cell.strip() for cell in line[line.startswith('|'):len(line) - line.endswith('|')].split('|')]
        rows.append(cells + [''] * (3 - len(cells)))
    return rows


def rows_without_a_test(text):
    """Rows that claim something but name no test (a heading row, `**Empty** | |`, claims nothing)."""
    bad = []
    for cells in edge_rows(text):
        if len(cells) != 3:
            bad.append(' | '.join(cells) + '  (not three cells)')
        elif not (cells[0].startswith('**') and not cells[1] and not cells[2]) and not re.search(r'`test_\w+`',
                                                                                                cells[2]):
            bad.append(cells[0])
    return bad


def caps_that_differ(text):
    """Caps whose number in the README (or docs/edge-cases.md, the full table) is not the number in the code, or that
    one side no longer names; a cap named twice must say the same number each time."""
    wrong = []
    for what, said, name, pattern in CAPS:
        with open(os.path.join(ROOT, 'whittlelib', name), encoding='utf-8') as f:
            in_code = set(re.findall(pattern, f.read()))
        in_readme = re.findall(said, text)
        if len(in_code) != 1 or not in_readme or set(in_readme) - in_code:
            wrong.append(f'{what}: README {in_readme or "names none"}, {name} {sorted(in_code) or "sets none"}')
    for what, said, value in NAMED:
        in_readme = re.findall(said, text)
        if set(in_readme) != {str(value)}:
            wrong.append(f'{what}: README {in_readme or "names none"}, code {value}')
    return wrong


class ReadmeTest(unittest.TestCase):
    def setUp(self):
        with open(README, encoding='utf-8') as f:
            self.text = f.read()

    def test_every_test_the_readme_names_exists(self):
        named = set(re.findall(r'`(test_\w+)`', self.text))
        self.assertGreater(len(named), 20, 'the README edge-case table names too few tests: was it cut?')
        existing = set(method_names(unittest.defaultTestLoader.discover(HERE, top_level_dir=HERE)))
        self.assertEqual(sorted(named - existing), [], 'the README names tests that do not exist')

    def test_every_edge_case_row_names_a_test(self):
        self.assertGreater(len(edge_rows(self.text)), 20, 'the edge-case table was not found or was cut')
        self.assertEqual(rows_without_a_test(self.text), [], 'edge-case rows that name no test')

    def test_every_run_block_holds_a_run(self):
        # two blocks never filled yet (end marker on the line right after the start) stayed empty through every
        # regeneration: readme_runs.py's pattern wanted a line between the markers, and only printed 'has no block'
        names = re.findall(r'<!-- run (\w+) -->', self.text)
        self.assertGreater(len(names), 5, 'the README run blocks were not found')
        empty = [name for name in names
                 if not re.search(rf'<!-- run {name} -->\n```\n\$ .*?\n```\n<!-- end {name} -->', self.text, re.S)]
        self.assertEqual(empty, [], 'README run blocks with no run in them')

    def test_every_cap_the_readme_names_is_the_one_in_the_code(self):
        with open(os.path.join(ROOT, 'docs', 'edge-cases.md'), encoding='utf-8') as f:
            docs = f.read()
        self.assertEqual(caps_that_differ(self.text + '\n' + docs), [])


if __name__ == '__main__':
    unittest.main()
