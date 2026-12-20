"""Jest prints a code frame (the input's own lines, numbered, `>` on the failing one) between an assertion's message and
its frames. The message reader stopped at that frame, so `Expected: 150 / Received: 120` became `Received: 0` in a
shrink and it was still "the same failure"; a thrown error (Jest prints `port missing in config`, no `Error:`) and a
`toEqual` diff were not read at all. Real captures: Jest 30.5.2 on node v24.14.0, Windows 11, `node
node_modules/jest/bin/jest.js <file>` (stdout and stderr, colours as Jest printed them); sources in
tests/fixtures/captured/jest/sources.

Run from the repository root:   python -m unittest discover -s tests -p test_jest_frames.py -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from whittlelib.fingerprint import signature, strict  # noqa: E402

JEST = os.path.join(HERE, 'fixtures', 'captured', 'jest')


def captured(name):
    with open(os.path.join(JEST, name), encoding='utf-8') as f:
        return f.read()


class JestCodeFrameTest(unittest.TestCase):
    def test_a_failed_tobe_keeps_its_values_past_the_code_frame(self):
        a = captured('a.txt')
        self.assertIn('Expected: N Received: N', signature(a))
        self.assertIn('Expected: 150 Received: 120', strict(a, ''))

    def test_the_same_failure_three_lines_lower_in_another_folder_reads_the_same(self):
        a, a2 = captured('a.txt'), captured('a2.txt')  # its code frame shows other lines, numbered otherwise
        self.assertEqual(signature(a), signature(a2))
        self.assertEqual(strict(a, ''), strict(a2, ''))

    def test_another_received_value_is_another_failure_in_the_final_check(self):
        # the drift the fresh attacker saw: parseDuration("2h30m") -> 120 shrunk to parseDuration("2") -> 0
        a, b = captured('a.txt'), captured('b.txt')
        self.assertEqual(signature(a), signature(b))  # the search masks the numbers ...
        self.assertNotEqual(strict(a, ''), strict(b, ''))  # ... the check of the answer keeps them

    def test_a_thrown_error_is_read_though_jest_prints_no_name(self):
        a, b = captured('thrown-a.txt'), captured('thrown-b.txt')
        self.assertIn('port missing in config', signature(a))
        self.assertNotEqual(signature(a), signature(b))  # `host missing in config` is another failure

    def test_a_toequal_diff_is_read_and_its_values_kept_in_the_final_check(self):
        a, b = captured('equal-a.txt'), captured('equal-b.txt')
        self.assertIn('- Expected', signature(a))
        self.assertNotEqual(strict(a, ''), strict(b, ''))  # received 3 against received 0

    def test_a_code_frame_never_becomes_part_of_the_message(self):
        for name in ('a.txt', 'thrown-a.txt', 'equal-a.txt'):
            self.assertNotIn(' | ', signature(captured(name)), name)  # `16 |   expect(...)` is the input, not the error


if __name__ == '__main__':
    unittest.main()
