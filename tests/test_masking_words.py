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
from whittlelib.fingerprint import Lines, remains_of, signature, strict, whole_alike  # noqa: E402
from whittlelib.masking import INPUT_WORD, Source, copied, mask  # noqa: E402
from whittlelib.scope import InputScope  # noqa: E402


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

    def test_a_quote_only_partly_from_the_input_is_not_copied(self):
        # `'EUR spot'` holds one word of the input (EUR) and one of the program's own (spot): no copy of the input, so
        # an answer quoting `'EUR'` (another lookup, another bug) prints a line the original never did. Read as a
        # copy because one of its words is in the input (blind planted bug: all -> any), it passed as the original's.
        src = Source('[rates]\ncurrency = "EUR"\namount = 12.50\n')
        self.assertTrue(copied('EUR', src, 2000))
        self.assertFalse(copied('EUR spot', src, 2000))

        def lines():
            return Lines(["KeyError: 'EUR spot'\n"], src, self.scope('rates.toml'))
        self.assertIn('never did', lines().new(["KeyError: 'EUR'\n"]))
        self.assertEqual(lines().new(["KeyError: 'EUR spot'\n"]), '')  # control: the same quote is the original's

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

    # fix round (a3-mask-fix-brief): each test below is built from its own small input

    def test_a_short_quoted_value_or_a_piece_of_an_input_token_is_compared_to_the_letter(self):
        # review H1: a quoted value too short to count as copied ('5', '//') or a piece of an input token ('13' of
        # 20251301) fell through to number and path masking, so '5' and '7' both read 'N' and '//' and '/*' both
        # read '<path>': two different errors read as one
        for src, one, other in (
            ('i = 5; j = 7\n', '5', '7'),
            ('a = b // c; d = /* e */ f\n', '//', '/*'),
            ('from=20251301 to=20251401\n', '13', '14'),
            ('codes 5abcd 7abcd\n', '5abc', '7abc'),
            ('ids: 1250 9990\n', '125', '999'),
        ):
            said = "ValueError: unexpected '{}'\n"
            self.assertFalse(whole_alike(strict(said.format(one), src), strict(said.format(other), src)), (one, other))
            self.assertTrue(whole_alike(strict(said.format(one), src), strict(said.format(one), src)), one)

    def test_a_value_that_names_what_failed_keeps_its_whole_words(self):
        # cause 3: `"row: on"` is what is left of `"arrow: on"` letter by letter, yet it names another rule; a copy of
        # the input that shrank keeps whole words, in order, or what is left of a run the letters round splits
        src = 'allow: row\narrow: on\nrow: on\n'
        said = 'ConfigError: blocked rule "{}"\n'
        self.assertFalse(whole_alike(strict(said.format('arrow: on'), src), strict(said.format('row: on'), src)))
        self.assertTrue(whole_alike(strict(said.format('arrow: on'), src), strict(said.format('arrow: on'), src)))
        lines = Lines([said.format('arrow: on')], Source(src), self.scope('rules.cfg', 'rules.whittled.cfg'))
        self.assertNotEqual(lines.new([said.format('row: on')]), '')
        self.assertEqual(lines.new([said.format('arrow: on')]), '')
        # words dropped whole, and a piece of a long run, still remain of it
        words = 'alpha beta CULPRIT gamma'
        self.assertTrue(whole_alike(strict(f'ValueError: bad "{words}"\n', words),
                                    strict('ValueError: bad "alpha CULPRIT"\n', words)))
        blob = 'k' * 30 + 'CULPRIT' + 'm' * 30
        self.assertTrue(whole_alike(strict(f'ValueError: bad "{blob}"\n', blob), strict('ValueError: bad "CULPRIT"\n', blob)))

    def test_pieces_of_long_runs_count_as_copied_only_where_the_letters_round_splits_them(self):
        # review M1: a data file's runs of 17+ letters are split by shrink's letters round, so a quoted culprit
        # inside one shrinks to itself and is still the input's; in source code only runs of 65+ are, so `test`
        # inside `testApplyDiscountRegular` stays no copy
        data = 'k;v\n1;' + 'q' * 20 + 'ZAP' + 'w' * 20 + '\n'
        said = "ValueError: unknown code '{}'\n"
        original = said.format('q' * 20 + 'ZAP' + 'w' * 20)
        as_data = Source(data, is_source=False)
        self.assertTrue(whole_alike(strict(original, as_data), strict(said.format('ZAP'), as_data)))
        self.assertFalse(whole_alike(strict(original, as_data), strict(said.format('PAZ'), as_data)))
        as_code = Source(data, is_source=True)
        self.assertFalse(whole_alike(strict(original, as_code), strict(said.format('ZAP'), as_code)))
        code = 'def testApplyDiscountRegular(self): pass\n'
        self.assertFalse(whole_alike(strict("ValueError: bad 'testApplyDiscountRegular'\n", code),
                                     strict("ValueError: bad 'test'\n", code)))

    def test_an_ordinary_line_may_echo_other_input_text(self):
        # review M2: a program that prints a record of its input (`header row: north`) prints another once the input
        # shrank; that line is no new failure. A line that looks like an error, or a program's message about its
        # input (`prog: ...`), must still keep the original's text
        src = 'north\nsouth\nZAP\neast\n'
        scope = self.scope('rows.txt', 'rows.whittled.txt')
        lines = Lines(['header row: north\nValueError: zap row north\n'], Source(src), scope)
        self.assertEqual(lines.new(['header row: ZAP\nValueError: zap row north\n']), '')
        self.assertNotEqual(lines.new(['header row: north\nValueError: zap row south\n']), '')
        prog = Lines(['rows.txt: no route to north\n'], Source(src), scope)
        self.assertNotEqual(prog.new(['rows.whittled.txt: no route to south\n']), '')

    def test_a_number_the_program_computed_is_no_copy_of_the_input(self):
        # keeps round 1's B06-class fix under M2's narrower echo check: `got: '2.40'` is computed (the input holds 2
        # and 40 only apart), so an answer whose test got `'Widget'` (an input word) prints another line
        src = "is(fmt(2, 40), '2.04', 'rounds half');\nmy $label = 'Widget';\n"
        scope = self.scope('money.t', 'money.whittled.t')
        tap = ("not ok 1 - rounds half\n#   Failed test 'rounds half'\n#   at money.t line 1.\n"
               "#          got: '{}'\n#     expected: '2.04'\n")
        lines = Lines([tap.format('2.40')], Source(src), scope)
        self.assertNotEqual(lines.new([tap.format('Widget').replace('money.t', 'money.whittled.t')]), '')
        self.assertEqual(lines.new([tap.format('2.40').replace('money.t', 'money.whittled.t')]), '')
        # a number the input holds as it is still reads as its copy
        self.assertTrue(whole_alike(strict("ValueError: bad amount '2.04'\n", src), strict("ValueError: bad amount '2.04'\n", src)))
        self.assertIn('<in>', strict("ValueError: bad amount '2.04'\n", src))

    def test_two_punctuation_characters_with_a_blank_between_are_no_copy(self):
        # second review's lead: copied() counted the blank inside '! !' toward its 3 characters
        src = 'x = a ! ! b\n'
        self.assertNotIn('<in>', strict("SyntaxError: unexpected '! !'\n", src))
        self.assertIn('<in>', strict("SyntaxError: unexpected '! ! b'\n", src))

    def test_a_source_line_the_input_echoes_shrinks_with_it(self):
        # cause 1: a traceback's indented source line, a compiler's suggestion under its gutter, and the
        # function gcc names in its `In function` line are the input's text: shrunk, they are no new failure
        py_src = 'subtotal_amount = 3\ntotal = subtotal_amount + rate\n'
        py_scope = self.scope('calc.py', 'calc.whittled.py')
        tb = ('Traceback (most recent call last):\n  File "{}", line {}, in <module>\n    {}\n'
              "NameError: name 'rate' is not defined\n")
        py = Lines([tb.format('calc.py', 2, 'total = subtotal_amount + rate')], Source(py_src), py_scope)
        self.assertEqual(py.new([tb.format('calc.whittled.py', 1, 'total=subtotal+rate')]), '')
        self.assertNotEqual(py.new([tb.format('calc.whittled.py', 1, 'print(brand_new_text)')]), '')
        # a number stays whole (the tokens round never cuts one): `202` is no copy of the input's `2025`
        years = Lines(['    year 2025\n'], Source('year = 2025\n'), py_scope)
        self.assertEqual(years.new(['    year 2025\n']), '')
        self.assertNotEqual(years.new(['    year 202\n']), '')
        rs_src = 'fn main() {\n    let mm = 2;\n    1 + qq;\n}\n'
        rs_scope = self.scope('calc.rs', 'calc.whittled.rs')
        rustc = ('error[E0425]: cannot find value `qq` in this scope\n --> {0}:{1}:9\n  |\n{1} | {2}\n  |   ^^\n  |\n'
                 'help: a local variable with a similar name exists\n  |\n{1} - {2}\n{1} + {3}\n  |\n')
        rs = Lines([rustc.format('calc.rs', 3, '    1 + qq;', '    1 + mm;')], Source(rs_src), rs_scope)
        self.assertEqual(rs.new([rustc.format('calc.whittled.rs', 1, 'fn main(){let mm=2;1+qq}',
                                              'fn main(){let mm=2;1+mm}')]), '')
        c_src = 'int compute_total_sum(void) {\n    int a = 0);\n}\n'
        c_scope = self.scope('calc.c', 'calc.whittled.c')
        gcc = "{}: In function \u2018{}\u2019:\n{}:2:14: error: expected \u2018;\u2019 before \u2018)\u2019 token\n"
        c = Lines([gcc.format('calc.c', 'compute_total_sum', 'calc.c')], Source(c_src), c_scope)
        self.assertEqual(c.new([gcc.format('calc.whittled.c', 'compute', 'calc.whittled.c')]), '')
        self.assertNotEqual(c.new([gcc.format('calc.whittled.c', 'main', 'calc.whittled.c')]), '')

    # round 2 (brief-fix2): shrunk short/numeric quotes, composed input numbers, numeric lists

    def test_a_short_quoted_value_matches_when_it_is_what_is_left_of_the_targets_copy(self):
        # item 1 (README headline demo): '1,50' shrinks to ',' — too short to count as copied on its own, yet it is
        # what is left of the target's copied value; empty/blank or unrelated values, and short-to-short ('5' vs '7'),
        # must still differ
        src = '{"items":[{"price":"1,50"}]}\n'
        said = "ValueError: could not convert string to float: '{}'\n"
        scope = self.scope('prices.json', 'prices.whittled.json')
        orig = said.format('1,50')
        lines = Lines([orig], Source(src, is_source=False), scope)
        for kept in (',', ',50'):
            ans = said.format(kept)
            self.assertTrue(whole_alike(strict(orig, src), strict(ans, src)), kept)
            self.assertTrue(whole_alike(strict(orig, src), strict(ans, src), unordered=True), kept)  # no crash
            self.assertEqual(lines.new([ans]), '', kept)
        # '1,' and '50' are no longer what is left of '1,50': a short value that still holds a word must keep the first
        # and the last character of the copy (see test_a_short_value_that_holds_a_word_of_the_copy_is_another_value)
        for wrong in ('', ' ', '5', ';', '1,', '50', '1'):
            ans = said.format(wrong)
            self.assertFalse(whole_alike(strict(orig, src), strict(ans, src)), wrong)
            self.assertNotEqual(lines.new([ans]), '', wrong)
        # short values compared to short values still read to the letter
        self.assertFalse(whole_alike(strict("ValueError: unexpected '5'\n", 'a = 5; b = 7\n'),
                                     strict("ValueError: unexpected '7'\n", 'a = 5; b = 7\n')))
        self.assertFalse(whole_alike(strict("ValueError: unexpected '//'\n", 'a // b /* c */\n'),
                                     strict("ValueError: unexpected '/*'\n", 'a // b /* c */\n')))
        # even when an unquoted word from the input (`float`) merges with `'1,50'` into one `<in>`
        merged_src = '{"float": 1, "items": [{"price": "1,50"}]}\n'
        self.assertTrue(whole_alike(strict(orig, merged_src), strict(said.format(','), merged_src)))
        self.assertFalse(whole_alike(strict(orig, merged_src), strict(said.format(''), merged_src)))
        for wrong in ('50', '1,', '1'):  # the word of the quoted value is no part of the input word that runs into it
            self.assertFalse(whole_alike(strict(orig, merged_src), strict(said.format(wrong), merged_src)), wrong)

    def test_a_short_value_that_holds_a_word_of_the_copy_is_another_value(self):
        # review 3 H-1 and item 2: a short literal value with a word in it may stand for the target's copy only when
        # it keeps the copy's first and last character and its list items ('1,3' of '1,2,3'); '15' of '-15' (the
        # sign), '50' of '1,50', '5' of '0.5', '1.3' of '1.2.3' and '2025-31' of '2025-12-31' are other values
        def word(part):  # what matched_echoes says of a literal value
            return ('', '') if INPUT_WORD.search(part) else None
        for part, whole in (('15', '-15'), ('50', '1,50'), ('5', '0.5'), ('1', '1,000'), ('3', '3.14'), ('b', 'a.b'),
                            ('1,', '1,50'), ('1.3', '1.2.3'), ('2025-31', '2025-12-31'), ('10.0.1', '10.0.0.1'),
                            ('12', '12:30'), ('a', 'a b'), ('3', '1,2,3'), ('2,3', '1,2,3'), ('1,2', '1,2,3')):
            self.assertFalse(remains_of(part, whole, split_long=False, literal_word=word(part)), (part, whole))
        for part, whole in ((',', '1,50'), (';', '1;50'), ('1,3', '1,2,3'), ('1, 3', '1, 2, 3'), ('1 3', '1 2 3'),
                            ('1,3', '1,2,3'), ('5,9', '5,2,9'), ('1,50', '1,50')):
            self.assertTrue(remains_of(part, whole, split_long=False, literal_word=word(part)), (part, whole))
        scope = self.scope('in.txt', 'in.whittled.txt')
        said = "ValueError: bad value '{}'\n"
        for src, one, other in (('a=-15\nb=15\n', '-15', '15'), ('a=1,25\na=1,50\nb=25\nb=50\n', '1,50', '50'),
                                ('p=0.5\nq=5\n', '0.5', '5'), ('a=1,000\nb=1\n', '1,000', '1'),
                                ('p=3.14\nq=3\n', '3.14', '3'), ('k=a.b\nm=b\n', 'a.b', 'b'),
                                ('d=2025-12-31\n', '2025-12-31', '2025-31'), ('v=1.2.3\n', '1.2.3', '1.3'),
                                ('v=10.0.0.1\n', '10.0.0.1', '10.0.1')):
            source = Source(src, is_source=False)
            self.assertFalse(whole_alike(strict(said.format(one), source), strict(said.format(other), source)),
                             (one, other))
            self.assertNotEqual(Lines([said.format(one)], source, scope).new([said.format(other)]), '', (one, other))

    def test_diff_compares_a_copy_of_the_input_to_the_letter(self):
        # review 3 M-1: in diff the input never shrinks, so '150' is no remains of '-150' (both held by the changed
        # lines); in shrink it still is what is left of the copy, as the input shrank
        scope = self.scope('in.txt', 'in.whittled.txt')
        said = "ValueError: value '{}' out of range\n"
        for src, one, other in (('a=-150\nb=150\n', '-150', '150'), ('a=1,500\nb=500\n', '1,500', '500'),
                                ('v=1.2.3\nw=1.3\n', '1.2.3', '1.3'), ('p=5,2,9\nx=5\ny=9\n', '5,2,9', '5,9')):
            source = Source(src, is_source=False)
            target, answer = strict(said.format(one), source), strict(said.format(other), source)
            self.assertFalse(whole_alike(target, answer, exact=True), (one, other))
            self.assertTrue(whole_alike(target, target, exact=True), one)
            lines = Lines([said.format(one)], source, scope)
            lines.exact = True
            self.assertNotEqual(lines.new([said.format(other)]), '', (one, other))
            self.assertEqual(lines.new([said.format(one)]), '', one)
        # shrink keeps its rule: 'BAD' still reads as what is left of a long token that held it
        source = Source('k=aaaaaaaaaaaaaaaaaaBADbbbbbbbbbbbbbbbbbbb\n', is_source=False)
        target = strict("ValueError: bad 'aaaaaaaaaaaaaaaaaaBADbbbbbbbbbbbbbbbbbbb'\n", source)
        shrunk = strict("ValueError: bad 'BAD'\n", source)
        self.assertTrue(whole_alike(target, shrunk))
        self.assertFalse(whole_alike(target, shrunk, exact=True))

    def test_a_quoted_value_made_of_input_numbers_is_compared_to_the_letter(self):
        # item 2 (review H-1): a quoted value composed from separate input numbers ('5,2' of ax=5 ay=2, '2025-13',
        # '1.2.3', '10 20', '$1.50') must not fall through to NUMBER masking where two distinct errors read 'N,N'
        scope = self.scope('in.txt', 'in.whittled.txt')
        for src, one, other in (
            ('ax=5\nay=2\nbx=7\nby=8\n', '5,2', '7,8'),
            ('year=2025\nmonth=13\nm2=14\n', '2025-13', '2025-14'),
            ('major=1\nminor=2\npatch=3\nalt=4\n', '1.2.3', '1.2.4'),
            ('w=10 h=20 h2=30\n', '10 20', '10 30'),
            ('a=0\nb=5\nc=7\n', '0-5', '0-7'),
            ('q=1 c=50 r=2 d=75\n', '$1.50', '$2.75'),
        ):
            said = "ValueError: bad value '{}'\n"
            self.assertFalse(whole_alike(strict(said.format(one), src), strict(said.format(other), src)), (one, other))
            self.assertTrue(whole_alike(strict(said.format(one), src), strict(said.format(one), src)), one)
            lines = Lines([said.format(one)], Source(src), scope)
            self.assertNotEqual(lines.new([said.format(other)]), '', (one, other))
            self.assertEqual(lines.new([said.format(one)]), '', one)
        # a computed timestamp whose digits are not in the input is still number-masked
        self.assertEqual(strict("ValueError: at '2026-12-20'\n", 'hello\n'), "ValueError: at 'N-N-N'")

    def test_a_quoted_list_of_input_numbers_may_shrink_to_some_of_them(self):
        # item 3 (review M-2): '1,2,3' held whole in the input shrinks to '1,3' (kept literal by item 2, matched to
        # the target's <in> by item 1, including when `row` merges with `'1,2,3'` into one <in>)
        src = 'row=1,2,3\nrow=4,5,6\n'
        said = "ValueError: bad row '{}'\n"
        scope = self.scope('rows.txt', 'rows.whittled.txt')
        orig = said.format('1,2,3')
        lines = Lines([orig], Source(src, is_source=False), scope)
        for shrunk in ('1,3', '1,2', '2,3'):
            ans = said.format(shrunk)
            self.assertTrue(whole_alike(strict(orig, src), strict(ans, src)), shrunk)
            self.assertEqual(lines.new([ans]), '', shrunk)
        for wrong in ('3,1', '1,4', '4,5,6', ''):
            ans = said.format(wrong)
            self.assertFalse(whole_alike(strict(orig, src), strict(ans, src)), wrong)
            self.assertNotEqual(lines.new([ans]), '', wrong)


    def test_a_quoted_name_that_lost_a_word_names_another_thing(self):
        # item 4: a quoted value of words joined by . / - :: (or all of it 'key: value') is a name; an answer whose copy
        # dropped one of its letter words names another thing. Data still loses words ('[BAD]' of '[7, BAD]')
        for part, whole in (('b.c', 'a.b.c'), ('.c', 'a.b.c'), ('http/level', 'log/http/level'),
                            ('/', 'log/http/level'),
                            ('level', 'log/http/level'), (': on', 'arrow: on'), (':', 'arrow: on'),
                            ('arrow:', 'arrow: on'), ('load app/main', 'load src/app/main'), ('1.2', 'v1.2'),
                            ('row on', 'arrow on'), ('id auto', 'grid auto'),  # no name, but a word cut short
                            # review 3 M-2: a name that lost a number word, its leading / or its ../
                            ('v1', 'v1.2'), ('host', 'host-10'), ('python3', 'python3.9'), ('api/v', 'api/v2'),
                            ('users/posts', 'users/42/posts'), ('/users/posts', '/users/42/posts'),
                            ('etc/app/conf', '/etc/app/conf'), ('lib/util', '../lib/util'),
                            ('run.sh', './run.sh'), ('load users/posts', 'load /users/42/posts'), ('load etc/app', 'load /etc/app')):
            self.assertFalse(remains_of(part, whole), (part, whole))
        for part, whole in (('a.b.c', 'a.b.c'), ('arrow:on', 'arrow: on'), ('[BAD]', '[7, BAD]'), (',', '1,50'),
                            ('n/', 'n/a'), ('13', '2025-13'), ('BAD', 'n1 n2 BAD'), ('load', 'load src/app/main'),
                            ('/users/42/posts', '/users/42/posts'), ('../lib/util', '../lib/util'),
                            ('load', 'load /users/42/posts'), ('BAD', 'alpha: hello world, culprit: BAD')):
            self.assertTrue(remains_of(part, whole), (part, whole))
        said = "ValueError: option {!r} is not supported here\n"
        src = 'server/port = 80\nlog/http/level = debug\n'
        orig = strict(said.format('log/http/level'), src)
        self.assertEqual(orig.echoes, ('log/http/level',))
        lines = Lines([said.format('log/http/level')], Source(src, is_source=False),
                      self.scope('k.txt', 'k.whittled.txt'))
        for other in ('/http/level', 'http/level', 'level', '/', 'log'):
            self.assertFalse(whole_alike(orig, strict(said.format(other), src)), other)
            self.assertNotEqual(lines.new([said.format(other)]), '', other)
        self.assertTrue(whole_alike(orig, strict(said.format('log/http/level'), src)))
        self.assertEqual(lines.new([said.format('log/http/level')]), '')
        rule = "ValueError: unknown setting {!r}\n"
        src = 'color: red\narrow: on\n'
        for other in (': on', ':', 'arrow:'):
            self.assertFalse(whole_alike(strict(rule.format('arrow: on'), src), strict(rule.format(other), src)), other)
        self.assertTrue(whole_alike(strict(rule.format('arrow: on'), src), strict(rule.format('arrow:on'), src)))
        payload = '{"a": 1, "items": [7, BAD]}'
        self.assertTrue(whole_alike(strict("ValueError: bad '[7, BAD]'\n", payload),
                                    strict("ValueError: bad '[BAD]'\n", payload)))

    def test_unquoted_path_copied_from_input_stays_distinct_in_strict_check(self):
        # Fix 2 (I42): two unquoted routes in the input (`api/v1/payments` vs `x/y/z`) both mask to `<path>` in
        # signature(), but the strict check treats a path-looking token copied from the input as `<in>` with its echo
        src = 'svc/ok/ep_01\nx/y/z\napi/v1/payments\nsvc/ok/ep_02\n'
        orig_err = 'ValueError: deprecated route api/v1/payments not allowed\n'
        other_err = 'ValueError: deprecated route x/y/z not allowed\n'
        self.assertEqual(signature(orig_err), 'ValueError: deprecated route <path> not allowed')
        self.assertEqual(signature(other_err), 'ValueError: deprecated route <path> not allowed')
        orig = strict(orig_err, src)
        other = strict(other_err, src)
        self.assertEqual(orig, 'ValueError: deprecated route <in> not allowed')
        self.assertEqual(orig.echoes, ('api/v1/payments',))
        self.assertEqual(other.echoes, ('x/y/z',))
        self.assertFalse(whole_alike(orig, other))
        self.assertTrue(whole_alike(orig, orig))
        # trailing punctuation stays outside the echo, and echoes stay in left-to-right order beside quoted copies
        mixed_src = 'api/v1/payments\ncustomer_42\n'
        mixed = strict("ValueError: route api/v1/payments, for 'customer_42'.\n", mixed_src)
        self.assertEqual(mixed, 'ValueError: route <in>, for <in>.')
        self.assertEqual(mixed.echoes, ('api/v1/payments', 'customer_42'))
        # paths NOT in the input (temp folders, candidate file paths) still mask to <path>
        temp_a = strict('ValueError: failed in /var/tmp/run_alpha/work/out.dat\n', src)
        temp_b = strict('ValueError: failed in /var/tmp/run_beta/work/out.dat\n', src)
        self.assertEqual(temp_a, 'ValueError: failed in <path>')
        self.assertEqual(temp_a.echoes, ())
        self.assertTrue(whole_alike(temp_a, temp_b))
        # a partial word match (`/etc` inside `foo/etcetera`) is not a copied path
        self.assertEqual(strict('ValueError: cannot open /etc\n', 'foo/etcetera\n'), 'ValueError: cannot open <path>')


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

    def test_diff_keeps_the_change_whose_error_quotes_the_original_number(self):
        # review H1 end to end: `gate: on` turns on the check of `p`; `q` is always checked. BAD fails on p's '6';
        # q's '9' alone fails on '9', which read the same ('N') as '6' and was printed as the verified cause
        gate = self.write(
            'gate.py',
            'import sys\n'
            "cfg = dict(line.split(':', 1) for line in open(sys.argv[1]).read().split('\\n') if ':' in line)\n"
            'cfg = {k.strip(): v.strip() for k, v in cfg.items()}\n'
            "for k in (['p'] if cfg.get('gate') == 'on' else []) + ['q']:\n"
            "    v = cfg.get(k, '0')\n"
            "    if v.isdigit() and int(v) % 3 == 0 and v != '0':\n"
            "        raise ValueError(f'multiple of three {v!r}')\n",
        )
        good = self.write('good.txt', 'gate: off\np: 4\nq: 5\n')
        bad = self.write('bad.txt', 'gate: on\np: 6\nq: 9\n')
        code, out = whittle('diff', good, bad, '--', PY, gate, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        self.assertIn('+ gate: on', out)
        self.assertIn('+ p: 6', out)
        self.assertNotIn('+ q: 9', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3', out)

    def test_shrink_does_not_take_a_shorter_name_inside_the_culprits(self):
        # cause 3 end to end: `row` is allowed and `arrow` is not; an answer failing on `row: on` names another rule
        rules = self.write(
            'rules.py',
            'import sys\nallowed = set()\n'
            "for line in open(sys.argv[1]).read().split('\\n'):\n"
            '    line = line.strip()\n'
            "    if line.startswith('allow:'):\n"
            "        allowed.update(n.strip() for n in line[6:].split(','))\n"
            "    elif ':' in line:\n"
            "        prop, val = (part.strip() for part in line.split(':', 1))\n"
            '        if not prop:\n'
            "            sys.exit('ConfigError: a rule with no name')\n"
            "        if val == 'on' and prop not in allowed:\n"
            '            sys.exit(f\'ConfigError: blocked rule "{prop}: on"\')\n',
        )
        lines = ['allow: row, col', 'row: on', 'col: on'] + [f'size{i}: {i}' for i in range(20)] + ['arrow: on']
        path = self.write('panel.cfg', '\n'.join(lines) + '\n')
        code, out = whittle('shrink', path, '--', PY, rules, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(b'arrow', read(os.path.join(self.dir, 'panel.whittled.cfg')))

    def test_shrink_cuts_a_quoted_culprit_out_of_a_long_data_token(self):
        # review M1 end to end: the culprit sits inside a 43-letter token of a data file; the letters round splits
        # it and the answer is the culprit alone
        tok = self.write(
            'tok.py',
            'import re, sys\n'
            "for tok in re.split(r'[\\s;]+', open(sys.argv[1]).read()):\n"
            "    if 'ZAP' in tok:\n"
            "        raise ValueError(f'unknown code {tok!r}')\n",
        )
        path = self.write('codes.txt', 'k;v\n7;plain\n8;' + 'q' * 20 + 'ZAP' + 'w' * 20 + '\n9;end\n')
        code, out = whittle('shrink', path, '--', PY, tok, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'codes.whittled.txt')), b'ZAP')

    def test_shrink_drops_the_record_a_log_line_echoes(self):
        # review M2 end to end: the program prints its first row; once that row goes, it prints another
        hdr = self.write(
            'hdr.py',
            'import sys\n'
            "rows = open(sys.argv[1]).read().split('\\n')\n"
            "print('header row:', rows[0])\n"
            'for row in rows:\n'
            "    if 'ZAP' in row:\n"
            "        raise ValueError('zap row')\n",
        )
        path = self.write('rows.txt', 'north\nsouth\nZAP\neast\n')
        code, out = whittle('shrink', path, '--', PY, hdr, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'rows.whittled.txt')), b'ZAP')

    def test_diff_keeps_the_changes_for_a_composed_numeric_error(self):
        # item 2 (review H-1) end to end: point a is checked only when mode=strict, point b always; BAD fails on
        # point '5,2' (ax=5, ay=2). Without the fix, '5,2' and '7,6' both masked to 'N,N' and diff blamed bx=7 alone
        pt = self.write(
            'pt.py',
            'import sys\n'
            'cfg = {}\n'
            "for line in open(sys.argv[1]).read().split('\\n'):\n"
            "    k, sep, v = line.partition('=')\n"
            '    if sep:\n'
            '        cfg[k.strip()] = v.strip()\n'
            "order = (['a'] if cfg.get('mode') == 'strict' else []) + ['b']\n"
            'for p in order:\n'
            "    x, y = cfg.get(p + 'x', '0'), cfg.get(p + 'y', '0')\n"
            '    if x.isdigit() and int(x) % 2:\n'
            "        raise ValueError(f'point {x + \",\" + y!r} is off the grid')\n",
        )
        good = self.write('goodq.txt', 'bx=4\nby=6\nmode=lax\nax=4\nay=2\n')
        bad = self.write('badq.txt', 'bx=7\nby=8\nmode=strict\nax=5\nay=2\n')
        code, out = whittle('diff', good, bad, '--', PY, pt, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 4 changes cause it', out)
        self.assertIn('+ mode=strict', out)
        self.assertIn('+ ax=5', out)
        self.assertNotIn('+ bx=7', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)

    def write_range_check(self, name, refused):
        # point a is checked only when mode=strict, point b always; a value that `refused` says is refused
        return self.write(
            name,
            'import sys\n'
            'cfg = {}\n'
            "for line in open(sys.argv[1]).read().split('\\n'):\n"
            "    k, sep, v = line.partition('=')\n"
            '    if sep:\n'
            '        cfg[k.strip()] = v.strip()\n'
            "order = (['a'] if cfg.get('mode') == 'strict' else []) + ['b']\n"
            'for k in order:\n'
            "    v = cfg.get(k, '0')\n"
            f'    if {refused}:\n'
            "        raise ValueError(f'value {v!r} is no good')\n",
        )

    def test_diff_keeps_the_sign_of_a_short_value(self):
        # review 3 H-1 end to end: BAD fails on a=-15 (strict), b=15 fails too but is another value, not '-15' with
        # its sign gone. Round 2 read '15' as what is left of '-15' and blamed b alone ('BAD - these fails that way 3/3')
        prog = self.write_range_check('rg.py', 'not 0 <= int(v) <= 10')
        good = self.write('goodr.txt', 'b=5\nmode=lax\na=5\n')
        bad = self.write('badr.txt', 'b=15\nmode=strict\na=-15\n')
        code, out = whittle('diff', good, bad, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        self.assertIn('+ a=-15', out)
        self.assertNotIn('+ b=15', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)

    def test_diff_keeps_the_first_item_of_a_short_list_value(self):
        # review 3 H-1: '50' is no remains of '1,50' (b=50 refused too, with a different value)
        prog = self.write_range_check('pv.py', "'50' in v.split(',')")
        good = self.write('goodv.txt', 'b=25\nmode=lax\na=1,25\n')
        bad = self.write('badv.txt', 'b=50\nmode=strict\na=1,50\n')
        code, out = whittle('diff', good, bad, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        self.assertIn('+ a=1,50', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)

    def test_shrink_keeps_the_sign_of_a_short_value(self):
        # review 3 H-1: x=-15 is out of range from below; round 2 shrank it to x=15 (out of range from above) and
        # said verified
        prog = self.write(
            'rs.py',
            'import sys\n'
            "for line in open(sys.argv[1]).read().split('\\n'):\n"
            "    k, sep, v = line.partition('=')\n"
            "    if sep and k.strip() == 'x':\n"
            '        if not 0 <= float(v) <= 10:\n'
            "            raise ValueError(f'value {v.strip()!r} out of range 0..10')\n",
        )
        path = self.write('neg.txt', 'name=demo\nx=-15\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'neg.whittled.txt')).strip(), b'x=-15')

    def test_diff_keeps_the_sign_of_a_held_value(self):
        # review 3 M-1 end to end: -150 and 150 are both held by the changed lines (b=150, a=-150); BAD fails on
        # a=-150 (strict), b=150 fails too but is another value, which round 2 read as the same failure
        prog = self.write_range_check('rg100.py', 'not 0 <= int(v) <= 100')
        good = self.write('goodr100.txt', 'b=50\nmode=lax\na=50\n')
        bad = self.write('badr100.txt', 'b=150\nmode=strict\na=-150\n')
        code, out = whittle('diff', good, bad, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        self.assertIn('+ a=-150', out)
        self.assertNotIn('+ b=150', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)

    def test_shrink_drops_middle_number_from_quoted_numeric_list(self):
        # item 3 (review M-2) end to end: a quoted numeric list shrinks from '1,2,3' to '1,3' and stays verified
        prog = self.write(
            'rowcheck.py',
            'import sys\n'
            "for line in open(sys.argv[1]).read().splitlines():\n"
            "    if line.startswith('row='):\n"
            "        val = line.split('=', 1)[1]\n"
            "        nums = val.split(',')\n"
            "        if '1' in nums and '3' in nums:\n"
            "            raise ValueError(f'bad row {val!r}')\n",
        )
        path = self.write('rows.txt', 'row=1,2,3\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'rows.whittled.txt')).strip(), b'row=1,3')


    def test_shrink_keeps_the_whole_name_a_checker_rejects(self):
        # item 4 end to end: the checker takes 'http/level' but not 'log/http/level'. 1b47ca9 verified 'log=' and
        # items 1-3 alone '/=' (both another option): a name that lost a word is another name
        prog = self.write(
            'keys.py',
            'import sys\n'
            "VALID = {'server/port', 'cache/size', 'http/level'}\n"
            'for line in open(sys.argv[1]).read().splitlines():\n'
            "    k, sep, v = line.partition('=')\n"
            '    if not sep:\n'
            '        continue\n'
            '    k = k.strip()\n'
            '    if k not in VALID:\n'
            "        raise ValueError(f'option {k!r} is not supported here')\n",
        )
        path = self.write('keys.txt', 'server/port = 80\ncache/size = 10\nlog/http/level = debug\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(b'log/http/level', read(os.path.join(self.dir, 'keys.whittled.txt')))

    def test_shrink_keeps_the_route_a_checker_rejects(self):
        # review 3 M-2 end to end: the router knows /users and /users/42 but not /users/42/posts. Round 2 verified
        # 'GET users/posts' (no route 'users/posts'), another route, and round 1 'GET posts'
        prog = self.write(
            'route.py',
            'import sys\n'
            "ROUTES = {'/users', '/users/42'}\n"
            "for line in open(sys.argv[1]).read().split('\\n'):\n"
            "    if line.startswith('GET '):\n"
            '        path = line[4:].strip()\n'
            '        if path and path not in ROUTES:\n'
            "            raise LookupError(f'no route {path!r}')\n",
        )
        path = self.write('route.txt', 'host=example\nGET /users/42/posts\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(b'/users/42/posts', read(os.path.join(self.dir, 'route.whittled.txt')))

    def test_shrink_keeps_the_setting_name_before_its_value(self):
        # item 4, review M-1 end to end: the program skips lines with no value and fails on an unknown name, printing
        # the whole line. Base and 1b47ca9 verified ':on' (the program then fails on the empty name)
        prog = self.write(
            'rules2.py',
            'import sys\n'
            "KNOWN = {'color', 'size', 'width'}\n"
            'for line in open(sys.argv[1]).read().splitlines():\n'
            "    name, sep, value = line.partition(':')\n"
            '    if not sep or not value.strip():\n'
            '        continue\n'
            '    if name.strip() not in KNOWN:\n'
            "        raise ValueError(f'unknown setting {line.strip()!r}')\n",
        )
        path = self.write('rules2.txt', 'color: red\nsize: 3\narrow: on\nwidth: 10\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(b'arrow', read(os.path.join(self.dir, 'rules2.whittled.txt')))

    def test_shrink_keeps_unquoted_slash_route_when_shorter_route_hits_same_line(self):
        # Fix 2 (a) (I42): unquoted `api/v1/payments` and shorter confuser `x/y/z` hit the same ValueError line;
        # the strict final check compares path-looking input copies so whittle searches again and keeps api/v1/payments
        prog = self.write(
            'validate_routes.py',
            'import sys\n'
            "routes = [l.strip() for l in open(sys.argv[1], 'r', encoding='utf-8') if l.strip()]\n"
            "for bad in ('api/v1/payments', 'x/y/z'):\n"
            '    if bad in routes:\n'
            "        raise ValueError(f'deprecated route {bad} not allowed')\n"
            "print('routes ok')\n",
        )
        lines = [f'svc/ok/ep_{i:02d}' for i in range(1, 55)]
        lines[6] = 'x/y/z'
        lines[44] = 'api/v1/payments'
        path = self.write('routes.txt', '\n'.join(lines) + '\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'routes.whittled.txt')).strip(), b'api/v1/payments')

    def test_shrink_verifies_when_error_prints_the_candidates_own_file_path(self):
        # Fix 2 (b): the error names the candidate's own file path (which differs per copy) alongside input text;
        # it must run on copies without failing otherwise and still verify
        prog = self.write(
            'cand_path.py',
            'import os, sys\n'
            'path = os.path.abspath(sys.argv[1])\n'
            'text = open(path, encoding="utf-8").read()\n'
            'if "BOOM" in text:\n'
            '    raise ValueError(f"failed reading {path}")\n',
        )
        path = self.write('sub/cand.txt', 'line1\nline2\nBOOM\nline3\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('fails otherwise', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'sub', 'cand.whittled.txt')).strip(), b'BOOM')

    def test_shrink_keeps_input_file_path_when_program_fails_cannot_open_it(self):
        # Fix 2 (c): an input lists `data/a/b.csv` and the program fails `cannot open data/a/b.csv`; it shrinks to
        # that line and verifies
        prog = self.write(
            'open_csv.py',
            'import sys\n'
            'for line in open(sys.argv[1], encoding="utf-8").read().splitlines():\n'
            '    if line.strip() == "data/a/b.csv":\n'
            '        raise OSError(f"cannot open {line.strip()}")\n',
        )
        path = self.write('files.txt', 'data/ok/one.csv\ndata/ok/two.csv\ndata/a/b.csv\ndata/ok/three.csv\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'files.whittled.txt')).strip(), b'data/a/b.csv')

    def test_shrink_masks_a_temp_folder_path_not_in_the_input_that_differs_between_runs(self):
        # Fix 2 (d): a temp folder path outside the input changes on every run and must still mask to <path>
        cnt = os.path.join(self.dir, 'run_cnt.txt')
        prog = self.write(
            'temp_path.py',
            f'import os, pathlib, sys, tempfile\n'
            'if "BOOM" not in open(sys.argv[1], encoding="utf-8").read():\n'
            '    sys.exit(0)\n'
            f'p = pathlib.Path({cnt!r})\n'
            'n = int(p.read_text()) if p.exists() else 0\n'
            'p.write_text(str(n + 1))\n'
            'folder = os.path.join(tempfile.gettempdir(), f"scratch_run_{n}", "stage", "out.dat")\n'
            'raise OSError(f"cannot write {folder}")\n',
        )
        path = self.write('temp_in.txt', 'ok1\nok2\nBOOM\nok3\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'temp_in.whittled.txt')).strip(), b'BOOM')


if __name__ == '__main__':
    unittest.main()
