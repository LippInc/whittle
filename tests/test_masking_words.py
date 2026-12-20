"""What counts as copied from the input (`whittlelib/masking.py`, `whittlelib/fingerprint.py`):
a piece of a message counts as copied only when it stands in the input as a whole token (or inside a >64-char
opaque blob that shrink's letters round can split), never as a substring of an ordinary identifier (`test` inside
`unittest`/`test_add`, `A` inside `A42`), and never when it is too short to be evidence of copying (one character
such as `";"` / `"*"` / `"A"`, or a 2-character pure-punctuation operator such as `"=="` / `"!="`). In Lines,
singular/plural forms stay symmetric with input words (`1 test` vs `6 tests`) and `<in>` echoes must remain of the
original's.

Run from the repository root:   python -m unittest discover -s tests -p test_masking_words.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_cli import CliTest, PY, read, whittle  # noqa: E402
from whittlelib.fingerprint import Lines, strict, whole_alike  # noqa: E402
from whittlelib.masking import Source, mask  # noqa: E402
from whittlelib.output import InputScope  # noqa: E402


class MaskingWordsUnitTest(unittest.TestCase):
    """Unit tests for copied(), copies(), Source.holds_word(), and Lines echo/plural handling."""

    def scope(self, *names):
        return InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=list(names))

    def test_one_char_quoted_punctuation_is_not_copied(self):
        # Break 1 (T02): `Unexpected ";"` and `Unexpected "*"` both became `<in>` because `;` and `*` occur in the
        # input, so a different syntax error verified as the same in Lines.
        bad_ts = 'function f(a: number, b: number) { const x = (a + b * ; return x; }\n'
        self.assertEqual(strict('X [ERROR] Unexpected ";"\n', bad_ts), 'ERROR: Unexpected ";"')
        self.assertNotEqual(strict('X [ERROR] Unexpected ";"\n', bad_ts),
                            strict('X [ERROR] Unexpected "*"\n', bad_ts))
        lines = Lines(['X [ERROR] Unexpected ";"\n'], Source(bad_ts), self.scope('bad.ts', 'bad.whittled.ts'))
        for other in ('*', '+', '-', '(', ')', '{', '}', ',', ':'):
            self.assertNotEqual(lines.new([f'X [ERROR] Unexpected "{other}"\n']), '', other)
        self.assertEqual(lines.new(['X [ERROR] Unexpected ";"\n']), '')
        # Spaces around a single punctuation character or a single letter are still 1-char tokens, not copied
        self.assertEqual(mask('Unexpected " ; "', Source(bad_ts), 2000), 'Unexpected " ; "')
        self.assertEqual(strict("ValueError: Unexpected 'A'\n", 'let A = 1; let B = 2;\n'),
                         "ValueError: Unexpected 'A'")
        self.assertNotEqual(
            Lines(["Unexpected 'A'\n"], Source('let A = 1; let B = 2;\n'), self.scope('a.ts')).new(["Unexpected 'B'\n"]),
            '',
        )

    def test_short_punctuation_operators_are_not_copied(self):
        # Class extension: 2-char pure-punctuation operators (`==`, `!=`, `=>`, `->`, `&&`, `||`) are syntax tokens,
        # not shrinking input payloads.
        src = 'if (a == b && c != d) { const fn = (x) => x || y; }\n'
        scope = self.scope('op.ts')
        self.assertNotEqual(Lines(['X [ERROR] Unexpected "=="\n'], Source(src), scope).new(['X [ERROR] Unexpected "!="\n']), '')
        self.assertNotEqual(Lines(['X [ERROR] Unexpected "=>"\n'], Source(src), scope).new(['X [ERROR] Unexpected "&&"\n']), '')
        self.assertEqual(strict('X [ERROR] Unexpected "=="\n', src), 'ERROR: Unexpected "=="')
        # Longer pure-punctuation payloads (3+ non-space chars) still match as copied
        punct_src = '------'
        self.assertTrue(whole_alike(strict("ValueError: bad '------'\n", punct_src),
                                    strict("ValueError: bad '---'\n", punct_src)))

    def test_one_letter_unquoted_word_is_not_copied(self):
        # Break 2 (T12): unquoted `A` matched inside `A42`, turning `<input>: A` into `<input>: <in>`.
        # Even if a single-letter identifier stands alone in the input, a 1-letter unquoted word is not evidence of copying.
        main_hs = (
            'debitAccount acct bal amt = if bal - amt < 0 then error ("negative balance for account " ++ acct) else bal\n'
            'transactions = [Tx "A10" 15, Tx "A42" 90]\n'
        )
        scope = self.scope('Main.hs', 'Main.whittled.hs')
        lines = Lines(['Main.hs: negative balance for account A42\n'], Source(main_hs), scope)
        self.assertNotEqual(lines.new(['Main.whittled.hs: A\n']), '')
        # Even when `A` IS a standalone word in the input, an unquoted 1-letter word is never masked as `<in>`
        with_standalone = main_hs + 'data Tag = A | B\n'
        lines_standalone = Lines(['Main.hs: negative balance for account A42\n'], Source(with_standalone), scope)
        self.assertNotEqual(lines_standalone.new(['Main.whittled.hs: A\n']), '')
        self.assertEqual(strict('ValueError: A\n', with_standalone), 'ValueError: A')

    def test_word_inside_identifier_is_not_copied(self):
        # Break 4 (T22, T23) and its class: `test` inside `unittest` / `test_add_entry` / `testApplyDiscountRegular`
        # (CamelCase too) is not a whole token and must not become `<in>`.
        py_src = (
            'import unittest\n'
            'class TestLedger(unittest.TestCase):\n'
            '    def test_add_entry(self): pass\n'
            '    def testApplyDiscountRegular(self): pass\n'
        )
        scope = self.scope('test_ledger.py', 'test_ledger_whittled.py')
        orig = 'Ran 6 tests in 0.002s\n\nFAILED (failures=1)\n'
        ans = 'Ran 1 test in 0.001s\n\nFAILED (failures=1)\n'
        self.assertEqual(Lines([orig], Source(py_src), scope).new([ans]), '')
        self.assertNotIn('<in>', mask('Ran 1 test in 0.001s', Source(py_src), 2000))
        # Quoted word that only occurs as a substring of an identifier is not copied either
        self.assertEqual(strict("ValueError: bad 'test'\n", py_src), "ValueError: bad 'test'")
        # Same for other count nouns inside identifiers (error in ValueError, item in LineItem, row in overdrawn)
        other_src = 'class LineItem: pass\ndef check(overdrawn): raise ValueError("bad")\n'
        for before, after in (
            ('3 errors generated\n', '1 error generated\n'),
            ('4 items checked\n', '1 item checked\n'),
            ('2 rows failed\n', '1 row failed\n'),
        ):
            self.assertEqual(Lines([before], Source(other_src), scope).new([after]), '', (before, after))
        # >64-char opaque blobs that shrink's letters round can split still match shrunk pieces (3+ chars)
        blob = 'a' * 60 + 'BAD' + 'b' * 60
        self.assertEqual(strict('ValueError: bad BAD\n', blob), 'ValueError: bad <in>')
        self.assertEqual(strict("ValueError: bad 'BAD'\n", blob), 'ValueError: bad <in>')

    def test_plural_line_stays_equal_when_input_holds_singular_or_plural_word(self):
        # Class extension of Break 4: even when the input holds the standalone word `test` (e.g. `# test ledger` or
        # JS `test("adds", ...)`) or `tests` (`from tests import ...`), Lines's PLURAL rule must stay symmetric.
        scope = self.scope('test_ledger.py', 'test_ledger_whittled.py')
        six = 'Ran 6 tests in 0.002s\n'
        one = 'Ran 1 test in 0.001s\n'
        for src in ('# test the ledger\n', 'from tests import helper\n', 'x = "a" * 70 + "test" + "b" * 70\n'):
            self.assertEqual(Lines([six], Source(src), scope).new([one]), '', src)
            self.assertEqual(Lines([one], Source(src), scope).new([six]), '', src)
        # Same for `error`/`errors` when input has `error` (like Haskell's `then error ...`)
        hs = 'debit = error "boom"\n'
        self.assertEqual(Lines(['3 errors found\n'], Source(hs), scope).new(['1 error found\n']), '')
        # Unrelated word is still a new line
        self.assertNotEqual(Lines([six], Source('# test the ledger\n'), scope).new(['Ran 1 check in 0.001s\n']), '')
        # 2-letter words ending in `s` (`as`, `is`) never stem to 1-letter words (`a`, `i`)
        self.assertNotEqual(Lines(['result a\n'], Source('import x as y\n'), scope).new(['result as\n']), '')
        # strict() does not conflate plural with singular
        self.assertEqual(strict('ValueError: tests\n', '# test\n'), 'ValueError: tests')

    def test_lines_checks_copied_echoes_against_original(self):
        # Class extension of Break 2 & Break 1: even when two distinct whole words both appear in the input
        # (`A10` vs `A42`, or `"foo"` vs `"bar"`), a line whose `<in>` echo does not remain of the original's is a new line.
        main_hs = (
            'debitAccount acct bal amt = error ("negative balance for account " ++ acct)\n'
            'transactions = [Tx "A10" 15, Tx "A42" 90]\n'
        )
        scope = self.scope('Main.hs', 'Main.whittled.hs')
        lines = Lines(['Main.hs: negative balance for account A42\n'], Source(main_hs), scope)
        self.assertNotEqual(lines.new(['Main.whittled.hs: A10\n']), '')
        self.assertEqual(lines.new(['Main.whittled.hs: negative balance for account A42\n']), '')
        self.assertEqual(lines.new(['Main.whittled.hs: A42\n']), '')
        # Quoted multi-char tokens both present in the input still stay distinct in Lines
        ts = 'const foo = 1; const bar = 2;\n'
        ts_lines = Lines(['X [ERROR] Unexpected "foo"\n'], Source(ts), self.scope('a.ts'))
        self.assertNotEqual(ts_lines.new(['X [ERROR] Unexpected "bar"\n']), '')
        self.assertEqual(ts_lines.new(['X [ERROR] Unexpected "foo"\n']), '')
        # Shrunk echo of a long blob still passes Lines
        blob = 'a' * 60 + 'BAD' + 'b' * 60
        blob_lines = Lines([f"ValueError: invalid payload '{blob}'\n"], Source(blob), self.scope('in.txt'))
        self.assertEqual(blob_lines.new(["ValueError: invalid payload 'BAD'\n"]), '')
        self.assertNotEqual(blob_lines.new(["ValueError: invalid payload 'DAB'\n"]), '')
        # Volatile echoes that already differ across the original's own runs are allowed
        vol = Lines(['Error: bad foo\n', 'Error: bad bar\n'], Source('foo bar baz'), self.scope('a.txt'))
        self.assertEqual(vol.new(['Error: bad baz\n']), '')


class MaskingWordsCliTest(CliTest):
    """End-to-end shrinks confirming no drift on 1-char syntax errors and no bogus second search on unittest."""

    def test_shrink_syntax_error_under_wrapper_does_not_drift_between_one_char_tokens(self):
        # Simulates T02: a wrapper prints a generic failure after a compiler's `Unexpected ";"` / `Unexpected "*"`.
        # Before the fix, `;` and `*` both became `<in>`, so `*` (`Unexpected "*"`) verified as matching `Unexpected ";"`.
        checker = self.write(
            'wrap_check.py',
            'import sys\n'
            'text = open(sys.argv[1]).read()\n'
            'if "* ;" in text or "*;" in text:\n'
            '    print(\'X [ERROR] Unexpected ";"\', file=sys.stderr)\n'
            '    print("Error: Command failed: child exited 1", file=sys.stderr)\n'
            '    print("    at runChild (node:internal/errors:985:15)", file=sys.stderr)\n'
            '    sys.exit(1)\n'
            'if "*" in text:\n'
            '    print(\'X [ERROR] Unexpected "*"\', file=sys.stderr)\n'
            '    print("Error: Command failed: child exited 1", file=sys.stderr)\n'
            '    print("    at runChild (node:internal/errors:985:15)", file=sys.stderr)\n'
            '    sys.exit(1)\n',
        )
        src = 'const a = 1;\nconst b = 2 * 3;\nconst c = (a + b * ;\n'
        path = self.write('bad.ts', src)
        code, out = whittle('shrink', path, '--', PY, checker, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        answer = read(os.path.join(self.dir, 'bad.whittled.ts'))
        self.assertIn(b';', answer)
        self.assertIn(b'*', answer)

    def test_shrink_unittest_does_not_trigger_bogus_second_search_on_ran_1_test(self):
        # Simulates T22/T23: shrinking a 6-test unittest file whose only failing test asserts `85 != 80`.
        # Before the fix, `test` matched inside `unittest`/`test_add`, causing `Ran 1 test` != `Ran 6 tests`,
        # a bogus second search, and a dummy passing `def test(self):` method.
        test_file = self.write(
            'test_calc.py',
            'import unittest\n\n'
            'class TestCalc(unittest.TestCase):\n'
            '    def test_add_one(self): self.assertEqual(1 + 1, 2)\n'
            '    def test_add_two(self): self.assertEqual(2 + 2, 4)\n'
            '    def test_sub_one(self): self.assertEqual(3 - 1, 2)\n'
            '    def test_vip_discount(self): self.assertEqual(\'vip\', \'std\')\n'
            '    def test_mul_one(self): self.assertEqual(2 * 3, 6)\n'
            '    def test_div_one(self): self.assertEqual(6 // 2, 3)\n',
        )
        code, out = whittle('shrink', 'test_calc.py', '-j', '4', '--', PY, '-m', 'unittest', '{}', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('test_vip_discount', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertNotIn('Ran 1 test', out)
        self.assertNotIn('searches again', out)
        saved = [line for line in out.splitlines() if '; saved to ' in line][0].split('; saved to ', 1)[1].split(' (')[0]
        answer = read(saved if os.path.isabs(saved) else os.path.join(self.dir, saved))
        self.assertIn(b'test_vip_discount', answer)
        self.assertEqual(answer.count(b'def test'), 1, answer)


if __name__ == '__main__':
    unittest.main()
