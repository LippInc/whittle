"""The folder in front of the input's name: where the original runs, an output names it with its folder (`File
"C:\\proj\\stats.py"`, `tests\\test_x.py:13:`, `FAILED tests/test_x.py::test_a`); a copy run alone names the copy,
whose work folder whittle reads as nothing (`File "stats.py"`, `FAILED test_x.py::test_a`), or on another drive
pytest leaves the file part out (`FAILED ::test_a`). On 340d5ef each of these read as another failure, and whittle
said "copied alone, test_x.py fails otherwise (... the same failure ...)" and wrote candidates into the user's folder.

Run from the repository root:   python -m unittest discover -s tests -p test_alike.py
"""
import contextlib
import os
import re
import string
import subprocess
import sys
import tempfile
import time  # process_time: load elsewhere cannot fail a speed check
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_cli import CliTest, PY, read, whittle  # noqa: E402
from whittlelib.fingerprint import Lines, signature  # noqa: E402
from whittlelib.masking import Source  # noqa: E402
from whittlelib.output import InputScope  # noqa: E402


# pytest in small, its report as pytest 9 prints it on Windows and Linux: the file part of a test's id is the path
# relative to where it runs, `/` between folders; on another drive there is none, so pytest leaves it empty, and its
# `file:line:` lines name the file by its whole path. Runs the test_ functions of the file it is given.
MINI_PYTEST = r'''import os, runpy, sys, traceback
path = sys.argv[1]
try:
    shown, nodeid = os.path.relpath(path), os.path.relpath(path).replace(os.sep, '/')
except ValueError:  # another drive
    shown, nodeid = os.path.abspath(path), ''
tests = {name: f for name, f in runpy.run_path(path).items() if name.startswith('test_') and callable(f)}
failed, passed = [], 0
for name, test in tests.items():
    try:
        test()
        passed += 1
    except Exception as error:
        frames = [f for f in traceback.extract_tb(error.__traceback__)
                  if os.path.abspath(f.filename) == os.path.abspath(path)]
        failed.append((name, error, frames))
print('.' * passed + 'F' * len(failed) + ' ' * 60 + '[100%]')
if failed:
    print('=' * 34 + ' FAILURES ' + '=' * 35)
    for name, error, frames in failed:
        print('_' * 32 + f' {name} ' + '_' * 33 + '\n')
        for frame in frames:
            print(f'>       {frame.line}\n')
            print(f'{shown}:{frame.lineno}: ' + (type(error).__name__ if frame is frames[-1] else ''))
        print(f'E       {type(error).__name__}: {error}')
    print('=' * 27 + ' short test summary info ' + '=' * 27)
    for name, error, _ in failed:
        print(f'FAILED {nodeid}::{name} - {type(error).__name__}: {error}')
    print(f'{len(failed)} failed, {passed} passed in 0.01s')
    sys.exit(1)
'''

TEST_X = '''RATES = {"EE": 22, "FI": 25, "DE": 19}


def rate(country):
    return RATES[country]


def test_known():
    assert rate("EE") == 22


def test_missing():
    assert rate("IT") == 0


def test_total():
    assert sum(RATES.values()) == 66
'''

STATS = '''"""Descriptive statistics."""


def mean(xs):
    """Arithmetic mean; an empty series counts as 0.

    >>> mean([1, 2, 3])
    2.0

    >>> mean([])
    0.0
    """
    return sum(xs) / len(xs)


def middle(xs):
    """Middle value.

    >>> middle([4, 1, 3])
    3
    """
    return sorted(xs)[len(xs) // 2]
'''


def report(nodeid, place):
    """What MINI_PYTEST prints for test_x.py's failing test_missing, its file named `nodeid` in the id and `place` in
    its `file:line:` lines."""
    return ('.F.' + ' ' * 60 + '[100%]\n' + '=' * 34 + ' FAILURES ' + '=' * 35 + '\n'
            + '_' * 32 + ' test_missing ' + '_' * 33 + '\n\n'
            '>       assert rate("IT") == 0\n\n'
            f'{place}:13: \n'
            '>       return RATES[country]\n\n'
            f'{place}:5: KeyError\n'
            "E       KeyError: 'IT'\n"
            + '=' * 27 + ' short test summary info ' + '=' * 27 + '\n'
            f"FAILED {nodeid}::test_missing - KeyError: 'IT'\n"
            '1 failed, 2 passed in 0.01s\n')


class InputFolderTest(unittest.TestCase):
    """The folder in front of the input's name, read in one place (InputScope.normalize) for every check after it:
    the signature, the strict fingerprint, each test's name and Lines."""

    def setUp(self):
        self.work = os.path.join(tempfile.gettempdir(), 'whittle-alike01')  # whittle's work folder, as named
        self.input = os.path.join(os.getcwd(), 'tests', 'test_x.py')  # tests/test_x.py, from where whittle runs
        self.scope = InputScope(self.work, paths=[self.input, self.input.replace('.py', '.whittled.py')],
                                names=['test_x.py', 'test_x.whittled.py'])
        self.copy = os.path.join(self.work, '3380', 'test_x.py')

    def test_a_test_id_that_names_the_input_reads_as_the_inputs_name(self):
        mangled = '::::' + '::'.join(p for p in self.copy.replace('\\', '/').split('/')[1:])  # GitHub's Windows form
        target = signature(report('tests/test_x.py', os.path.join('tests', 'test_x.py')), self.scope)
        self.assertEqual(target, "test_x.py::test_missing: KeyError: 'IT'")
        for nodeid, place in [('test_x.py', self.copy),  # a copy, the same drive
                              ('', self.copy),  # a copy on another drive than the project
                              (mangled, self.copy),
                              (self.input.replace('\\', '/'), self.input)]:  # the input by its whole path
            self.assertEqual(signature(report(nodeid, place), self.scope), target, nodeid)

    def test_a_test_in_another_file_keeps_its_folder(self):
        target = signature(report('tests/test_x.py', 'tests/test_x.py'), self.scope)
        for nodeid in ['tests/test_other.py',  # another file
                       'pkg_b/test_x.py',  # a file of the same name in another folder
                       '::::Users::runner::AppData::Local::Temp::not-whittle::3380::test_x.py']:  # not whittle's
            self.assertNotEqual(signature(report(nodeid, nodeid), self.scope), target, nodeid)
        self.assertEqual(self.scope.normalize('FAILED pkg_b/test_x.py::test_a'), 'FAILED pkg_b/test_x.py::test_a')
        self.assertEqual(self.scope.normalize('FAILED tests/test_other.py::test_a'),
                         'FAILED tests/test_other.py::test_a')
        for hostile in ['FAILED te\0sts/test_x.py::test_a', 'File "C:\\a\0b\\test_x.py", line 3', 'x/' * 5000 + 'test_x.py']:
            self.assertEqual(self.scope.normalize(hostile), hostile)  # a NUL in a path, a long one: no crash, kept

    def test_a_run_of_slashes_is_read_in_bounded_time(self):
        # driver's review: FOLDER_PART ending in `[\\/]+`, repeated, read n slashes in 2^n steps (24: 1.4 s; a 40-slash
        # comment banner quoted in a compiler error never ended)
        scope = InputScope(tempfile.gettempdir(), paths=[os.path.abspath('stats.py')], names=['stats.py'])
        for text in [' ' + '/' * 40 + ' x', ' ' + '/' * 40 + 'stats.pyc', ' ' + '\\' * 40 + 'stats.pyc',
                     ' file:' + '/' * 40 + 'stats.pyc', 'FAILED ' + '::' * 40 + 'stats.pyc::t']:
            start = time.process_time()
            scope.normalize(text)
            self.assertLess(time.process_time() - start, 1, text)
        here = InputScope(tempfile.gettempdir(), paths=[os.path.abspath(os.path.join('tests', 'stats.py'))],
                          names=['stats.py'])
        self.assertEqual(here.normalize('FAILED tests//stats.py::t'), 'FAILED stats.py::t')  # a double slash still leads

    def test_a_64_kb_run_of_slashes_is_read_in_bounded_time(self):
        # the work folder's name with any prefix (`_rel_re`) was tried inside a run of slashes too, and split it n^2 ways:
        # 16,000 slashes took 6 s, a 64 KB line more than a minute. A work folder that starts with / (Linux, macOS:
        # /tmp/...) did the same in its absolute form (12 s), and `file:` split the run between scheme and folder (2.6 s)
        n = 65536
        for temp in (tempfile.gettempdir(), '/tmp'):  # this machine's, and the POSIX form on any machine
            scope = InputScope(temp, paths=[os.path.join(temp, 'proj', 'stats.py')], names=['stats.py'])
            for text in [' ' + '/' * n + ' x', ' ' + '\\' * n + ' x', ' ' + './' * (n // 2) + 'x', ' ' + '../' * (n // 3) + 'x',
                         ' C:' + '/' * n + 'x', ' file:' + '/' * n + 'x', ' ' + '/' * n + scope.root_name + ' x',
                         ' ' + '..//' * (n // 4) + 'x', ' ' + '.' * n + '/x', ' ' + ('..' + '/' * 1000) * 60 + 'x']:
                start = time.process_time()
                scope.normalize(text)
                self.assertLess(time.process_time() - start, 1, (temp, text[:12]))  # 0.05 s on a laptop: room for a slow runner

    def test_other_runners_test_names_read_the_input_by_its_name(self):
        here = os.path.join(os.getcwd(), 'tests', 'sum.test.ts')
        scope = InputScope(self.work, paths=[here], names=['sum.test.ts'])
        reports = {'vitest': lambda f: (f' FAIL  {f} > sum > adds\nAssertionError: expected 3 to be 4\n'
                                        + '⎯' * 30 + '\n Test Files  1 failed (1)\n'),
                   'node --test TAP': lambda f: f'TAP version 13\nnot ok 1 - {f}\n  ---\n  error: boom\n  ...\n1..1\n'}
        for runner, make in reports.items():
            target = signature(make('tests/sum.test.ts'), scope)
            self.assertTrue(target.startswith('sum.test.ts'), (runner, target))
            self.assertEqual(signature(make(os.path.join(self.work, '12', 'sum.test.ts')), scope), target, runner)
            self.assertNotEqual(signature(make('pkg/sum.test.ts'), scope), target, runner)

    def test_an_empty_file_part_is_the_input_only_for_one_input_file(self):
        self.assertEqual(self.scope.normalize("FAILED ::test_a - KeyError: 'IT'"),
                         "FAILED test_x.py::test_a - KeyError: 'IT'")
        self.assertEqual(self.scope.normalize('::test_a FAILED   [ 50%]'), 'test_x.py::test_a FAILED   [ 50%]')
        self.assertEqual(self.scope.normalize("error: '::test_a' was not declared"),
                         "error: '::test_a' was not declared")  # not a test report: C++'s global ::name
        tree = InputScope(self.work, relative_is_input=True)  # a diff of folders: which file is not known
        self.assertEqual(tree.normalize('FAILED ::test_a - x'), 'FAILED ::test_a - x')
        two = InputScope(self.work, paths=[self.input, 'other.py'], names=['test_x.py', 'other.py'])
        self.assertEqual(two.normalize('FAILED ::test_a - x'), 'FAILED ::test_a - x')

    def test_lines_read_the_inputs_folder_as_nothing_and_another_folder_as_another_file(self):
        def doctest(place, line):
            return ('*' * 70 + f'\nFile "{place}", line {line}, in stats.mean\nFailed example:\n    mean([])\n'
                    'Exception raised:\n    Traceback (most recent call last):\n'
                    f'      File "{place}", line 13, in mean\n        return sum(xs) / len(xs)\n'
                    '    ZeroDivisionError: division by zero\n' + '*' * 70 + '\n'
                    '1 items had failures:\n   1 of   2 in stats.mean\n***Test Failed*** 1 failures.\n')
        here = os.path.join(os.getcwd(), 'stats.py')
        scope = InputScope(self.work, paths=[here], names=['stats.py'])
        lines = Lines([doctest(here, 10)], Source(STATS), scope)
        self.assertEqual(lines.new([doctest(os.path.join(self.work, '7', 'stats.py'), 6)]), '')  # a copy
        self.assertEqual(lines.new([doctest('stats.py', 6)]), '')
        spaced = os.path.join(os.getcwd(), 'Jo Smith', 'my project', 'stats.py')  # a blank in the input's folder
        scope_spaced = InputScope(self.work, paths=[spaced], names=['stats.py'])
        self.assertEqual(Lines([doctest(spaced, 10)], Source(STATS), scope_spaced).new(
            [doctest(os.path.join(self.work, '7', 'stats.py'), 6)]), '')
        elsewhere = os.path.join(os.path.dirname(os.getcwd()), 'other-folder', 'stats.py')
        self.assertIn('prints a line the original never did', lines.new([doctest(elsewhere, 6)]))
        self.assertIn('prints a line the original never did',
                      lines.new([doctest(here, 6) + 'RuntimeError: something else\n']))
        pytest = Lines([report('tests/test_x.py', os.path.join('tests', 'test_x.py'))], Source(TEST_X), self.scope)
        self.assertEqual(pytest.new([report('', self.copy)]), '')
        self.assertEqual(pytest.new([report('test_x.py', self.copy)]), '')
        self.assertIn('never', pytest.new([report('pkg_b/test_x.py', os.path.join('pkg_b', 'test_x.py'))]))


class CopiedAloneTest(CliTest):
    """Shrinks whose original, copied alone, fails as it does where it is: the search runs on copies."""

    def assertOnCopies(self, code, out):
        self.assertEqual(code, 0, out)
        self.assertNotIn('fails otherwise', out)
        # not the note of copies a killed whittle left (`... had left beside it`), which any start may print
        self.assertNotIn('writes each candidate beside it', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)

    def test_a_doctest_whose_report_names_the_inputs_folder(self):
        path = self.write('stats.py', STATS)
        code, out = whittle('shrink', path, '-j', '4', '--', PY, '-m', 'doctest', '{}')
        self.assertOnCopies(code, out)
        saved = re.search(r'; saved to (.+?)(?: \(kept original name\))?$', out, re.M)
        self.assertIsNotNone(saved, out)
        answer = read(os.path.join(self.dir, saved[1]))  # doctest imports stats.whittled.py as a package: kept name
        self.assertIn(b'mean([])', answer)
        self.assertRegex(answer, rb'/\s*len\(xs\)')

    def shrink_test_x(self, cwd):
        sim = self.write('mini_pytest.py', MINI_PYTEST)
        self.write('tests/test_x.py', TEST_X)
        code, out = whittle('shrink', os.path.join('tests', 'test_x.py'), '-j', '4', '--', PY, sim, '{}', cwd=cwd)
        self.assertOnCopies(code, out)
        answer = read(os.path.join(self.dir, 'tests', 'test_x.whittled.py'))
        self.assertIn(b'RATES', answer)
        self.assertIn(b'rate("IT")', answer)
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, 'tests'))), ['test_x.py', 'test_x.whittled.py'])
        return out

    def test_a_pytest_file_in_a_subfolder(self):
        out = self.shrink_test_x(self.dir)
        self.assertIn("target: exit 1: test_x.py::test_missing: KeyError: 'IT'", out)

    @unittest.skipUnless(os.name == 'nt', 'drive letters are Windows')
    def test_a_pytest_file_on_another_drive_than_the_work_folder(self):
        letter = next((f'{c}:' for c in reversed(string.ascii_uppercase[7:])
                       if not os.path.exists(f'{c}:\\')), None)
        if letter is None:
            self.skipTest('no free drive letter')
        try:
            made = subprocess.run(['subst', letter, self.dir], capture_output=True).returncode == 0
        except OSError:
            made = False
        if not made or not os.path.isdir(letter + '\\'):
            self.skipTest('subst could not make a drive')
        try:
            if os.path.splitdrive(tempfile.gettempdir())[0].upper() == letter:
                self.skipTest('the temp folder is on that drive')
            self.shrink_test_x(letter + '\\')
        finally:
            with contextlib.suppress(OSError):
                subprocess.run(['subst', letter, '/D'], capture_output=True)
        self.assertFalse(os.path.exists(letter + '\\'), f'subst {letter} /D left the drive')


if __name__ == '__main__':
    unittest.main()
