"""End-to-end tests: run whittle.py as a user would, on small fixtures, and check what it prints and writes.

Run from the repository root with only the standard library:   python -m unittest discover -s tests
The git tests skip themselves when git is not installed.
"""
import collections
import concurrent.futures
import contextlib
import json
import re
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WHITTLE = os.path.join(os.path.dirname(HERE), 'whittle.py')
FIXTURES = os.path.join(HERE, 'fixtures')
PY = sys.executable


def fixture(name):
    return os.path.join(FIXTURES, name)


def whittle(*args, cwd=None, env=None, timeout=600):
    """Run whittle; return (exit code, everything it printed)."""
    done = subprocess.run([PY, WHITTLE, *args], capture_output=True, cwd=cwd, env=env, timeout=timeout)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def together(*jobs):
    """Run each job (a function of no arguments) in a thread of its own, side by side, and return what each returned,
    in order; a job's exception is raised here. For whittle runs that do not touch one another: each waits on
    processes, so the test takes as long as its slowest run, not all of them."""
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as pool:
        return [future.result() for future in [pool.submit(job) for job in jobs]]


def price_list(items=40, bad_at=23):
    """A JSON price list where one item has the price "1,50" (crashes parse_price; JSON stays valid)."""
    rows = [{'sku': f'A{i:03}', 'name': f'item {i}', 'price': '1,50' if i == bad_at else i + 0.5, 'tags': ['x', 'y']}
            for i in range(items)]
    return json.dumps({'currency': 'EUR', 'items': rows}, indent=2).encode()


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def remove(path):
    """Delete a test folder. Git makes its object files read-only, and Windows will not delete those as they are."""
    def writable_then_retry(func, name, _):
        with contextlib.suppress(OSError):
            os.chmod(name, stat.S_IWRITE)
            func(name)
    shutil.rmtree(path, **{'onexc' if sys.version_info >= (3, 12) else 'onerror': writable_then_retry})


def ignores_case(folder):
    """Does the file system under `folder` read README and readme as one name?"""
    probe = os.path.join(folder, 'case-probe')
    with open(probe, 'w'):
        pass
    try:
        return os.path.exists(os.path.join(folder, 'CASE-PROBE'))
    finally:
        os.remove(probe)


def alive(pid):
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


SEEN = "import os, sys\ndata = open(sys.argv[1], 'rb').read()\nseen = open(sys.argv[2]).read().split().count(data.hex()) if os.path.exists(sys.argv[2]) else 0\nopen(sys.argv[2], 'a').write(data.hex() + '\\n')\nif b'BAD' in data and seen < 3:\n    raise ValueError('bad')\n"  # fails only the first 3 times its exact input runs


class CliTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-test-')
        self.addCleanup(remove, self.dir)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        return path

    def assertCleanExit(self, out):
        self.assertNotIn('Traceback', out, 'whittle must fail with one sentence, never a traceback')

    def state(self, name, data=None):
        """A file a test's script keeps its state in from run to run, in a folder of its own:
        whittle puts back what runs write at the top of the input's folder and start folder."""
        os.makedirs(os.path.join(self.dir, 'state'), exist_ok=True)
        return self.write(f'state/{name}', data) if data is not None \
            else os.path.join(self.dir, 'state', name)


class ShrinkTest(CliTest):
    def test_a_different_key_is_a_different_failure(self):
        # Row 23 has no "price"; the script reads "name" first. While every quoted value was masked, KeyError: 'name'
        # read as the same failure, and the shrink drifted to {"rows":[{}]}: another bug (found 2026-12-19).
        rows = [{'name': f'item {i}', 'price': i + 0.5} for i in range(40)]
        del rows[23]['price']
        path = self.write('rows.json', json.dumps({'rows': rows}, indent=2))
        script = self.write('total.py', 'import json, sys\n\ndef total(rows):\n    s = 0\n    for row in rows:\n'
                            '        label = row["name"]\n        s += row["price"]\n    return s\n\n'
                            'print(total(json.load(open(sys.argv[1]))["rows"]))\n')
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: KeyError: 'price' in total", out)
        answer = json.loads(read(os.path.join(self.dir, 'rows.whittled.json')))
        self.assertEqual([sorted(row) for row in answer['rows']], [['name']])  # one row: a name, no price

    def test_a_key_with_a_dash_a_dot_or_a_digit_is_a_different_failure_too(self):
        # held-out attack: keys of letters and _ only stayed in the fingerprint, so 'tax-rate' drifted to
        # 'unit-price' (and rate2 to price2, tax.rate to unit.price), with "verified"
        cases = (('unit-price', 'tax-rate'), ('price2', 'rate2'), ('unit.price', 'tax.rate'))

        def shrink(number, price, rate):  # one folder of its own each, so the three searches run side by side
            items = [{'sku': f'A{i}', price: i + 0.5, rate: 0.2} for i in range(12)]
            del items[7][rate]
            path = self.write(f'{number}/inv.json', json.dumps({'items': items}, indent=2))
            script = self.write(f'{number}/inv.py', f'import json, sys\nfor item in json.load(open(sys.argv[1]))["items"]:\n'
                                                    f'    total = item["{price}"] * (1 + item["{rate}"])\n')
            return script, whittle('shrink', path, '--', PY, script, '{}')
        ran = together(*[lambda n=n, case=case: shrink(n, *case) for n, case in enumerate(cases)])
        for n, ((_, rate), (script, (code, out))) in enumerate(zip(cases, ran)):
            self.assertEqual(code, 0, out)
            done = subprocess.run([PY, script, os.path.join(self.dir, str(n), 'inv.whittled.json')], capture_output=True)
            self.assertIn(f"KeyError: '{rate}'", done.stderr.decode(), out)  # the answer still lacks the rate

    def test_keys_differing_only_in_digits_are_different_failures(self):
        # 'col1' and 'col2' both became 'colN' when digits inside kept quotes were masked, drifting to BUG_2
        path = self.write('keys.txt', 'BUG_1\nBUG_2\n')
        script = self.write('key_prog.py', 'import sys\nt = open(sys.argv[1]).read()\n'
                                           "if 'BUG_1' in t and 'BUG_2' in t: {}['col1']\n"
                                           "elif 'BUG_2' in t: {}['col2']\n")
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: KeyError: 'col1'", out)
        self.assertEqual(read(os.path.join(self.dir, 'keys.whittled.txt')), b'BUG_1BUG_2')
        done = subprocess.run([PY, script, os.path.join(self.dir, 'keys.whittled.txt')], capture_output=True)
        self.assertIn("KeyError: 'col1'", done.stderr.decode(), out)

    def test_keys_with_spaces_are_different_failures(self):
        # quoted keys with a space ('first name', 'last name') both became <str>, drifting to BUG_2
        path = self.write('keys.txt', 'BUG_1\nBUG_2\n')
        script = self.write('key_prog.py', 'import sys\nt = open(sys.argv[1]).read()\n'
                                           "if 'BUG_1' in t and 'BUG_2' in t: {}['first name']\n"
                                           "elif 'BUG_2' in t: {}['last name']\n")
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: KeyError: 'first name'", out)
        self.assertEqual(read(os.path.join(self.dir, 'keys.whittled.txt')), b'BUG_1BUG_2')
        done = subprocess.run([PY, script, os.path.join(self.dir, 'keys.whittled.txt')], capture_output=True)
        self.assertIn("KeyError: 'first name'", done.stderr.decode(), out)

    def test_keys_with_spaces_and_digits_are_different_failures(self):
        # quoted keys with both a space and a digit ('item 1' vs 'item 2') became <str>; single-line JSON also shrank
        # slowly without bracket rounds
        alt = self.write('alt.py', 'import pathlib\np = pathlib.Path(r"' + os.path.join(self.dir, 'c.txt') + '")\n'
                                   'n = int(p.read_text()) if p.exists() else 0\np.write_text(str(n + 1))\n'
                                   'raise KeyError("item 1" if n % 2 == 0 else "item 2")\n')
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, alt)
        self.assertEqual(code, 1, out)
        self.assertIn("2x  exit 1: KeyError: 'item 1'", out)
        self.assertIn("2x  exit 1: KeyError: 'item 2'", out)
        rows = [{'item 1': f'row {i}', 'item 2': i + 0.5} for i in range(16)]
        del rows[11]['item 2']
        path = self.write('table.json', json.dumps({'rows': rows}))  # single-line JSON
        script = self.write('sum_items.py', 'import json, sys\n\ndef total(rows):\n    s = 0\n'
                            '    for row in rows:\n        label = row["item 1"]\n        s += row["item 2"]\n'
                            '    return s\nprint(total(json.load(open(sys.argv[1]))["rows"]))\n')
        code, out = whittle('shrink', path, '--max-runs', '300', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: KeyError: 'item 2' in total", out)
        self.assertNotIn('another whole error', out)
        self.assertNotIn('stopped early', out)
        runs = int(re.search(r'in (\d+) runs', out)[1])
        self.assertLess(runs, 250, out)
        ans = read(os.path.join(self.dir, 'table.whittled.json'))
        self.assertLess(len(ans), 30, ans)
        done = subprocess.run([PY, script, os.path.join(self.dir, 'table.whittled.json')], capture_output=True)
        self.assertIn("KeyError: 'item 2'", done.stderr.decode(), out)

    def test_single_line_json_loses_whole_bracketed_parts_in_few_runs(self):
        # the bracket rounds. The item rounds (comma-separated items) find the same answer without them, only slower:
        # this table took 116 runs instead of 91 with -j 1, so the 250 above no longer saw them go
        rows = [{'item 1': f'row {i}', 'item 2': i + 0.5} for i in range(16)]
        del rows[11]['item 2']
        path = self.write('table.json', json.dumps({'rows': rows}))  # single-line JSON
        script = self.write('sum_items.py', 'import json, sys\n\ndef total(rows):\n    s = 0\n'
                            '    for row in rows:\n        label = row["item 1"]\n        s += row["item 2"]\n'
                            '    return s\nprint(total(json.load(open(sys.argv[1]))["rows"]))\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')  # -j 1: the same runs on every machine
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: KeyError: 'item 2' in total", out)
        self.assertLess(len(read(os.path.join(self.dir, 'table.whittled.json'))), 30)
        runs = int(re.search(r'in (\d+) runs', out)[1])
        self.assertLess(runs, 100, out)

    def test_commas_left_leading_by_removed_items_are_tidied_in_one_run(self):
        # items taken out of the front of a list leave `[, , x25` : the tidy drops all those commas, not one at a time,
        # or each of the candidates that leaves two or more in front is a run lost (15 runs here, 17 when it drops one)
        items = ', '.join('BOOM' if i == 25 else f'x{i}' for i in range(40))
        script = self.write('names.py', 'import collections, sys\nt = open(sys.argv[1]).read()\n'
                            'eval(t, {}, collections.defaultdict(int))  # a SyntaxError for `[, x]`, another failure\n'
                            'if "BOOM" in t:\n    raise ValueError("boom")\n')
        code, out = whittle('shrink', self.write('list.txt', f'[{items}]'), '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'list.whittled.txt')), b'BOOM')
        self.assertLessEqual(int(re.search(r'in (\d+) runs', out)[1]), 16, out)

    def test_octal_and_consecutive_escapes_keep_their_bug(self):
        # octal (\777 vs \444) and consecutive (\x81\x82 vs \x91\x92) escapes became <path> and shrank to 0 bytes
        path = self.write('oct.txt', 'HEADER\nnoise1\nnoise2\nBAD_OCT\n')
        script = self.write('oct.py', 'import re, sys\nt = open(sys.argv[1]).read()\n'
                                      "if 'HEADER' not in t: re.compile(r'\\444')\n"
                                      "if 'BAD_OCT' in t: re.compile(r'\\777')\n")
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn(r'octal escape value \777', out)
        self.assertEqual(read(os.path.join(self.dir, 'oct.whittled.txt')), b'HEADERBAD_OCT')

    def test_relative_paths_that_change_between_runs_still_shrink(self):
        # relative path whose first folder changes per run (work_a/sub/file.dat vs work_b/sub/file.dat) split a failure
        cnt = os.path.join(self.dir, 'cnt.txt')
        script = self.write('rel.py', f'import pathlib, sys\nif "BOOM" not in open(sys.argv[1]).read(): sys.exit(0)\n'
                                      f'p = pathlib.Path({cnt!r})\nn = int(p.read_text()) if p.exists() else 0\n'
                                      'p.write_text(str(n + 1))\n'
                                      'raise OSError(f"cannot read work_{chr(97 + n % 3)}/sub/file.dat")\n')
        path = self.write('rel.txt', 'a\nb\nBOOM\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('cannot read <path> in <module>', out)
        self.assertEqual(read(os.path.join(self.dir, 'rel.whittled.txt')), b'BOOM')
        code, out = whittle('check', '--runs', '3', '-j', '1', '--', PY, script, path)
        self.assertEqual(code, 0, out)
        self.assertIn('3x  exit 1: OSError: cannot read <path> in <module>', out)

    def test_shrink_keeps_the_real_bug(self):
        path = self.write('prices.json', price_list())
        minified = self.write('prices.min.json', 'a real minified file, which whittle must never overwrite')
        code, out = whittle('shrink', path, '--', PY, fixture('price.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'target: exit 1: ValueError: .+ in parse_price')
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        result = read(os.path.join(self.dir, 'prices.whittled.json'))
        # a dangling comma never blocks the last item's removal; the price keeps its comma: an emptied price
        # (`float('')`) is another failure than the bad one (`float('1,50')`)
        self.assertEqual(result, b'{"items":[{"price":","}]}')
        json.loads(result)  # the default fingerprint keeps the JSON valid: only then does parse_price crash
        self.assertEqual(read(minified), b'a real minified file, which whittle must never overwrite')
        crash = subprocess.run([PY, fixture('price.py'), os.path.join(self.dir, 'prices.whittled.json')],
                               capture_output=True, text=True)
        self.assertIn('in parse_price', crash.stderr)

    def test_mailbox_keeps_the_stdlib_bug_and_any_failure_drifts(self):
        path = os.path.join(self.dir, 'list.mbox')
        subprocess.run([PY, fixture('make_mailbox.py'), path, '40'], check=True)  # both stdlib bugs are in 40 messages too
        drift = os.path.join(self.dir, 'drift.mbox')  # a copy of its own: the two searches run side by side
        shutil.copyfile(path, drift)
        (code, out), (_, _) = together(
            lambda: whittle('shrink', path, '--', PY, fixture('mailstats.py'), '{}'),
            lambda: whittle('shrink', drift, '--any-failure', '--', PY, fixture('mailstats.py'), '{}'))
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'target: exit 1: IndexError: .+ in startswith_fws')
        result = read(os.path.join(self.dir, 'list.whittled.mbox'))
        self.assertIn(b'()b@example.com', result)  # gh-159621 kept, not the easier crashes around it
        self.assertLess(len(result), 120)
        self.assertEqual(read(os.path.join(self.dir, 'drift.whittled.mbox')), b'')  # an empty archive: ZeroDivisionError

    def test_any_failure_drifts_to_an_easier_bug(self):
        path = self.write('prices.json', price_list())
        code, out = whittle('shrink', path, '--any-failure', '--', PY, fixture('price.py'), '{}')
        self.assertEqual(code, 0, out)
        crash = subprocess.run([PY, fixture('price.py'), os.path.join(self.dir, 'prices.whittled.json')],
                               capture_output=True, text=True)
        self.assertNotEqual(crash.returncode, 0)
        self.assertNotIn('in parse_price', crash.stderr)  # a different, easier failure: the drift whittle prevents

    def test_same_answer_with_one_or_four_jobs(self):
        paths = {jobs: self.write(f'j{jobs}.json', price_list(items=12, bad_at=7)) for jobs in ('1', '4')}
        ran = together(*[lambda jobs=jobs: whittle('shrink', paths[jobs], '-j', jobs, '--', PY, fixture('price.py'), '{}')
                         for jobs in paths])  # side by side: the two searches share nothing
        results = []
        for jobs, (code, out) in zip(paths, ran):
            self.assertEqual(code, 0, out)
            results.append(read(os.path.join(self.dir, f'j{jobs}.whittled.json')))
        self.assertEqual(results[0], results[1])

    def test_commas_the_file_has_itself_are_kept(self):
        # The comma tidy must stay off for a file with its own dangling commas: here (1,) is a tuple, (1) is not.
        path = self.write('values.py', 'a = [1, 2]\nx = (1,)\nb = 3\n')
        script = 'import sys\nns = dict()\nexec(open(sys.argv[1]).read(), ns)\nassert type(ns["x"]) is not tuple, "tuple"'
        # (dict(), not {}: whittle puts the candidate's path in place of every {} in the command, as find -exec does)
        code, out = whittle('shrink', path, '--', PY, '-c', script, '{}')
        self.assertEqual(code, 0, out)
        # the pair pass may drop ( and ) together (x=1, is still a tuple); the comma that makes the tuple must stay
        answer = read(os.path.join(self.dir, 'values.whittled.py'))
        self.assertIn(b'1,', answer)
        ns = dict()
        exec(answer, ns)
        self.assertIs(type(ns['x']), tuple, answer)

    def test_a_culprit_inside_a_long_word_shrinks_to_itself(self):
        # letters, digits and _ used to be one token, so the answer kept the whole line around the culprit
        lines = [f'line_{i:06d}_{"BOOM" if i == 1234 else "ok"}_{"x" * 60}\n' for i in range(3000)]
        path = self.write('big.txt', ''.join(lines))
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'big.whittled.txt')), b'BOOM')

    def test_a_culprit_inside_one_long_word_of_letters(self):
        # held-out attack: letters only, so the token round saw one 10,004-byte word and kept it whole (100 %)
        path = self.write('w.txt', 'a' * 5000 + 'BOOM' + 'b' * 5000)
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'w.whittled.txt')), b'BOOM')

    def test_a_culprit_inside_a_long_run_of_blanks(self):
        # held-out attack: 100 KB of spaces with one tab in the middle was one unit (blanks were never cut), kept whole
        path = self.write('ws.txt', b' ' * 50_000 + b'\t' + b' ' * 50_000)
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', r'\t')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'ws.whittled.txt')), b'\t')

    def test_a_word_of_a_megabyte_is_cut_into_pieces_first(self):
        # split byte by byte at once it took 120 runs and 21 s; pieces of 64 first, 55 runs and 4 s (-j 4)
        path = self.write('m.txt', 'a' * 500_000 + 'BOOM' + 'b' * 500_000)
        code, out = whittle('shrink', path, '-j', '1', '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'm.whittled.txt')), b'BOOM')
        self.assertLess(int(re.search(r'in (\d+) runs', out).group(1)), 80, out)

    def test_a_culprit_between_underscores(self):
        lines = [f'line_{i:06d}_{"BOOM" if i == 77 else "ok"}_end\n' for i in range(200)]  # no run longer than 16
        code, out = whittle('shrink', self.write('u.txt', ''.join(lines)), '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'u.whittled.txt')), b'BOOM')

    def test_an_error_on_stderr_survives_a_flood_on_stdout(self):
        # held-out attack: the error came first on stderr, then 72 KB of log on stdout; one merged 64 KB tail lost
        # the error, and the shrink drifted to the easier bug (an empty file) with "verified". Here 108 KB of log
        # (120 KB on Windows, \r\n) come before it and after it: in one merged stream it would sit past both ends whittle reads.
        script = self.write('prog.py', 'import sys\nd = open(sys.argv[1]).read()\n'
                                       'if "HEADER" not in d: said = "ValueError: missing header\\n"\n'
                                       'elif "BOOM" in d: said = "RuntimeError: real crash\\n"\n'
                                       'else: sys.exit(0)\nprint("LOG_LINE\\n" * 12000)\nsys.stdout.flush()\n'
                                       'sys.stderr.write(said)\nsys.stderr.flush()\nprint("LOG_LINE\\n" * 12000)\n'
                                       'sys.exit(1)\n')
        code, out = whittle('shrink', self.write('in.txt', 'HEADER\nline1\nline2\nBOOM\n'), '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: RuntimeError: real crash', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'HEADERBOOM')

    def test_an_error_on_stderr_survives_a_flood_of_error_looking_lines_on_stdout(self):
        # the middle of a long stream is searched for error lines, 100 at most. In one merged stream the error would sit
        # among 6000 `failed` lines before it, past those 100 and in neither end: the streams are read apart
        script = self.write('prog.py', 'import sys\nd = open(sys.argv[1]).read()\n'
                                       'if "HEADER" not in d: said = "ValueError: missing header\\n"\n'
                                       'elif "BOOM" in d: said = "RuntimeError: real crash\\n"\n'
                                       'else: sys.exit(0)\nsys.stdout.write("failed to retry\\n" * 6000)\nsys.stdout.flush()\n'
                                       'sys.stderr.write(said)\nsys.stderr.flush()\n'
                                       'sys.stdout.write("failed to retry\\n" * 6000)\nsys.exit(1)\n')
        code, out = whittle('shrink', self.write('in.txt', 'HEADER\nline1\nline2\nBOOM\n'), '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: RuntimeError: real crash', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'HEADERBOOM')

    def test_an_error_before_a_long_dump_on_the_same_stream_is_seen(self):
        # held-out attack: a traceback, then 78 KB of state dump on the same stderr; a 64 KB tail lost the traceback and
        # the shrink drifted to an empty file with "verified". The first 64 KB are read too. The dump here is 156 KB,
        # past the 128 KB read whole, so the first-and-last-64-KB branch is the one tested.
        script = self.write('prog.py', 'import sys\nd = open(sys.argv[1]).read()\n'
                                       'if "HEADER" not in d: sys.stderr.write("ValueError: missing header\\n")\n'
                                       'elif "BOOM" in d: sys.stderr.write("RuntimeError: real crash\\n")\n'
                                       'else: sys.exit(0)\nsys.stderr.write("state_row=ok\\n" * 12000)\nsys.exit(1)\n')
        code, out = whittle('shrink', self.write('in.txt', 'HEADER\nline1\nline2\nBOOM\n'), '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: RuntimeError: real crash', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'HEADERBOOM')

    def test_an_exception_that_echoes_a_long_input_still_shrinks(self):
        # held-out attack: ValueError(f'bad payload: {text!r}') on a 72 KB input; the tail cut the line's start off, so
        # every candidate under 64 KB looked like another failure and the shrink stalled at 65,538 bytes
        script = self.write('echo.py', 'import sys\nt = open(sys.argv[1]).read()\n'
                                       "if 'TRIGGER' in t: raise ValueError(f'bad payload: {t!r}')\n")
        data = ('tok ' * 750 + '\n') * 24 + 'TRIGGER\n'
        code, out = whittle('shrink', self.write('p.txt', data), '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        # TRIGGER alone: the target's <str> takes any quoted text, a plain word too (on e3c1732 it stopped at TRIGGER\n,
        # as 'TRIGGER' read as a key, another fingerprint)
        self.assertEqual(read(os.path.join(self.dir, 'p.whittled.txt')), b'TRIGGER')

    def test_match_sees_a_needle_before_a_long_log(self):
        # held-out attack: FATAL_NEEDLE, then 72 KB of log on stdout: --match saw only the tail and said "passes".
        # 144 KB of log here, past the 128 KB read whole, so the needle is found in the first 64 KB.
        script = self.write('prog.py', 'import sys\nd = open(sys.argv[1]).read()\n'
                                       'print("FATAL_NEEDLE: corruption" if "BOOM" in d else "fine")\n'
                                       'print("log line\\n" * 16000)\nsys.exit(1)\n')
        code, out = whittle('shrink', self.write('in.txt', 'a\nb\nBOOM\n'), '--match', 'FATAL_NEEDLE', '--', PY,
                            script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'BOOM')

    def test_compiler_output_keeps_the_real_error_instead_of_the_summary(self):
        # held-out attack: clang_sim printed the real error first and `1 error generated.` last; signature() took the
        # summary line and shrank repro.c to 0 bytes with "verified"
        path = self.write('repro.c', 'int main() {\n    int unused = 42;\n    TRIGGER_ICE;\n    return 0;\n}\n')
        script = self.write('clang_sim.py',
                            'import sys\nfn = sys.argv[1]\nsrc = open(fn).read()\n'
                            "if 'int main()' not in src or 'return 0;' not in src:\n"
                            "    sys.stderr.write(f'{fn}:1:1: error: expected external declaration\\n1 error generated.\\n')\n"
                            '    sys.exit(1)\n'
                            "if 'TRIGGER_ICE' in src:\n"
                            "    sys.stderr.write(f'{fn}:3:5: error: internal compiler codegen failure\\n1 error generated.\\n')\n"
                            '    sys.exit(1)\n')
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: error: internal compiler codegen failure', out)
        result = read(os.path.join(self.dir, 'repro.whittled.c'))
        self.assertIn(b'TRIGGER_ICE', result)
        self.assertIn(b'int main()', result)
        self.assertIn(b'return 0;', result)

    def test_backslash_escapes_are_not_masked_as_paths(self):
        # held-out attack: `\z` and `\q` both became `<path>` in mask(), so shrinking drifted and ended at 0 bytes
        path = self.write('patterns.txt', 'HEADER\nnoise1\nnoise2\nBAD_REGEX\n')
        script = self.write('re_check.py',
                            'import re, sys\nt = open(sys.argv[1]).read()\n'
                            "if 'HEADER' not in t:\n    re.compile(r'\\q')\n"
                            "if 'BAD_REGEX' in t:\n    re.compile(r'\\z')\n")
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn(r'bad escape \z at position N', out)
        self.assertEqual(read(os.path.join(self.dir, 'patterns.whittled.txt')), b'HEADERBAD_REGEX')

    def test_match_anchors_work_with_crlf_and_no_match_says_so(self):
        # held-out attack: `--match '^ERROR_42$'` missed `ERROR_42\r\n` on Windows and falsely said "passes in all 3 runs"
        path = self.write('m.txt', 'keep\nBOOM\n')
        script = self.write('crlf_err.py',
                            'import sys\n'
                            "if 'BOOM' in open(sys.argv[1]).read():\n"
                            "    sys.stdout.buffer.write(b'ERROR_42\\r\\n')\n"
                            '    sys.exit(1)\n')
        code, out = whittle('shrink', '--match', '^ERROR_42$', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'm.whittled.txt')), b'BOOM')
        code, out = whittle('shrink', '--match', '^OTHER$', path, '--', PY, script, '{}')
        self.assertEqual(code, 3, out)
        self.assertIn("--match '^OTHER$' was not found in the output", out)
        self.assertNotIn('passes', out)
        self.assertCleanExit(out)

    def test_an_earlier_answer_is_replaced_and_said(self):
        path = self.write('data.json', '{"a": 1, "b": "BOOM"}')
        earlier = self.write('data.whittled.json', 'an earlier answer')
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertIn('whittled.json (replacing the file that was there)', out)
        self.assertEqual(read(earlier), b'BOOM')
        code, out = whittle('shrink', self.write('fresh.json', 'BOOM'), '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertNotIn('replacing', out)

    def test_an_answer_that_does_not_fail_again_is_not_verified(self):
        # held-out attack: it printed "verified: fails as the target in 0/3 runs". Here BAD fails only the first 3
        # times its exact bytes run: the trust runs; the check of the answer runs them again and passes
        script, log = self.write('seen.py', SEEN), self.state('seen.log')
        # --in-place: a copy, and a sibling, are past BAD's 3 failing runs, so they pass
        code, out = whittle('shrink', self.write('in.txt', 'BAD'), '-j', '1', '--in-place', '--', PY, script, '{}',
                            log)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: the answer fails as the target in 0/3 runs', out)
        self.assertNotIn('\nverified', out)
        good, bad = self.write('g.txt', 'a\nok\nb\n'), self.write('b.txt', 'a\nBAD\nb\n')
        code, out = whittle('diff', good, bad, '-j', '1', '--in-place', '--', PY, script, '{}',
                            self.state('seen2.log'))
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: GOOD + these fails as the target 0/3', out)
        self.assertNotIn('so reverting just these ends this failure', out)

    def test_a_removal_that_fails_only_with_its_comma(self):
        # held-out attack: the tidy took the comma DROP's removal left before `}`, so `KEEP,}` was never tried and
        # the answer kept DROP; the removals the tidy changed are now tried as they are too
        script = self.write('c.py', "import sys\nd = open(sys.argv[1]).read()\n"
                                    "if 'KEEP,' in d and '}' in d: raise ValueError('needs comma')\n")
        path = self.write('need_comma.txt', 'header\nKEEP,\nDROP\n}\nfooter\n')
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'need_comma.whittled.txt')), b'KEEP,}')
        code, out = whittle('shrink', path, '--max-runs', '20', '--', PY, script, '{}')
        self.assertEqual(out.count('stopped early'), 1, out)  # a stopped search starts no second pass

    def test_nothing_to_remove_reads_100_percent(self):
        code, out = whittle('shrink', self.write('x.txt', 'BOOM'), '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertIn('4 bytes -> 4 bytes (100 %)', out)
        self.assertEqual(read(os.path.join(self.dir, 'x.whittled.txt')), b'BOOM')  # nothing went: the answer is the input

    def test_a_long_answer_is_saved_not_printed(self):
        lines = ''.join(f'line {i}\n' for i in range(100)) + 'BOOM\n'  # --max-runs 6: the first runs and the check,
        code, out = whittle('shrink', self.write('big.txt', lines), '--max-runs', '6', '--', PY,  # none for the search
                            fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'big.whittled.txt')), lines.encode())
        self.assertNotIn('---', out)  # an answer over 400 bytes is in the file, not on the screen
        self.assertNotIn('line 99', out)

    def test_raw_bytes_survive_byte_exact(self):
        filler = b''.join(b'line %d \xe9t\xe9\r\n' % i for i in range(30))  # Latin-1: invalid UTF-8 on purpose
        path = self.write('raw.bin', filler + b'\x00\xff\xfe BOOM\r\n' + filler)
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', r'\xff\xfe', 'BOOM', r'\r\n')
        self.assertEqual(code, 0, out)
        result = read(os.path.join(self.dir, 'raw.whittled.bin'))
        for needle in (b'\xff\xfe', b'BOOM', b'\r\n'):
            self.assertIn(needle, result)
        self.assertLessEqual(len(result), 12)

    def test_the_answer_on_screen_keeps_its_line_ends(self):
        # held-out attack: on Windows the answer `BAD1\r\nBAD2` came out on the screen as `BAD1\r\r\nBAD2`
        path = self.write('crlf.txt', b'x\r\n' * 20 + b'BAD1\r\nBAD2' + b'\r\ny' * 20)
        done = subprocess.run([PY, WHITTLE, 'shrink', path, '--', PY, fixture('contains.py'), '{}', r'BAD1\r\nBAD2'],
                              capture_output=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(read(os.path.join(self.dir, 'crlf.whittled.txt')), b'BAD1\r\nBAD2')
        self.assertTrue(done.stdout.endswith(f'---{os.linesep}BAD1{os.linesep}BAD2{os.linesep}'.encode()), done.stdout)

    def test_stdin_is_fed_when_there_is_no_placeholder(self):
        path = self.write('in.txt', 'a\nb\nneedle\nc\n')
        code, out = whittle('shrink', path, '--', PY, '-c',
                            'import sys\nif "needle" in sys.stdin.read(): raise SystemExit("found it")')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'needle')

    def test_the_run_count_is_what_found_the_answer_in_both_modes(self):
        # held-out attack: diff printed "(10 runs)" after running 20, while shrink counted its check runs too; both
        # now count the runs that found the answer, and the check's runs show as N/N on the verified line
        counter = self.write('count.py', "import os, sys, uuid\nopen(os.path.join(sys.argv[2], uuid.uuid4().hex), "
                             "'w').close()\nif b'BOOM' in open(sys.argv[1], 'rb').read():\n    raise ValueError('boom')\n")
        for inputs, checks, said in (([self.write('in.txt', 'a\nb\nBOOM\nc\n')], 3, r'in (\d+) runs; saved'),
                                     ([self.write('g.txt', 'a\n'), self.write('b.txt', 'a\nBOOM\nb\n')], 6, r'\((\d+) runs\):')):
            runs = tempfile.mkdtemp(dir=self.dir)
            code, out = whittle('shrink' if len(inputs) == 1 else 'diff', *inputs, '-j', '4', '--', PY, counter, '{}', runs)
            self.assertEqual(code, 0, out)
            self.assertEqual(int(re.search(said, out)[1]) + checks, len(os.listdir(runs)), out)

    def test_max_runs_writes_the_best_so_far(self):
        path = self.write('prices.json', price_list(items=60))
        code, out = whittle('shrink', path, '--max-runs', '40', '-j', '2', '--', PY, fixture('price.py'), '{}')
        self.assertIn('stopped early', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        result = read(os.path.join(self.dir, 'prices.whittled.json'))
        self.assertLess(len(result), len(price_list(items=60)))

    def test_timeout_is_a_failure_and_kills_the_whole_tree(self):
        path, pids = self.write('in.txt', 'a\nb\nloop\nc\n'), os.path.join(self.dir, 'pid')
        code, out = whittle('check', '--runs', '2', '--timeout', '3', '--', PY, fixture('hang.py'), path, pids)
        self.assertIn('2x  timeout', out)
        time.sleep(0.5)
        children = [int(read(os.path.join(self.dir, name))) for name in os.listdir(self.dir) if name.startswith('pid.')]
        self.assertEqual(len(children), 2)
        self.assertFalse(any(alive(pid) for pid in children), 'a grandchild outlived the timeout')

    def test_a_hang_is_a_weak_target_and_an_empty_answer_to_it_is_not_verified(self):
        # a parser's endless loop was shrunk to one byte that hangs for another reason (a wait for a header that
        # never comes), printed as a plain `verified`, exit 0; any hang reads as the target's
        hang = self.write('hang.py', 'import sys, time\nd = open(sys.argv[1]).read()\n'
                                     'if sys.argv[2] == "empty" and not d or not d.startswith("x") and d:\n'
                                     '    time.sleep(60)  # waits for a header: another hang\n'
                                     'if "LOOP" in d:\n    time.sleep(60)  # the real bug\n')
        for how, said, exit_code in (('other', 'verified (by timeout only): fails as the target', 0),
                                     ('empty', 'NOT verified: the answer fails as the target in 3/3 runs, but it is '
                                               'empty: every run hung', 1)):
            with self.subTest(how=how):
                path = self.write(f'in-{how}.txt', 'x LOOP y\n')
                code, out = whittle('shrink', path, '--timeout', '3', '-j', '4', '--', PY, hang, '{}', how)
                self.assertIn('compared by timeout only', out)
                self.assertIn(said, out)
                self.assertEqual(code, exit_code, out)

    # a loader that stops at the first key set twice in a section and names no key, only where it is (tomllib's
    # `Cannot overwrite a value (at line 13, column 10)`), as python 3.9 has no tomllib
    DUPLICATE_KEYS = ('import sys\nseen, section = set(), ""\n'
                      'for number, line in enumerate(open(sys.argv[1]).read().split("\\n"), 1):\n'
                      '    line = line.strip()\n'
                      '    if line.startswith("["):\n        section = line\n        continue\n'
                      '    if "=" not in line:\n        continue\n'
                      '    key = (section, line.split("=")[0].strip())\n'
                      '    if key in seen:\n'
                      '        raise ValueError(f"Cannot overwrite a value (at line {number}, column {len(line) + 1})")\n'
                      '    seen.add(key)\n')

    def test_a_message_that_names_only_a_line_keeps_the_place_it_names(self):
        # held-out attacker set 5, H08: a TOML file with two duplicate keys, `ttl` in [cache] first, then `pool` in
        # [database]; the masked message reads alike for both, and whittle verified `pool=5\npool=10`, a place the
        # original never failed at
        loader = self.write('load.py', self.DUPLICATE_KEYS)
        path = self.write('app.toml', '# settings\ntitle = "inventory"\nversion = 3\n\n[server]\nhost = "0.0.0.0"\n'
                                      'port = 8080\n\n[cache]\nenabled = true\nttl = 60\nttl = 120\n\n[database]\n'
                                      'url = "postgres://db/inventory"\npool = 5\npool = 10\n')
        code, out = whittle('shrink', path, '--', PY, loader, '{}')
        self.assertEqual(code, 0, out)
        answer = read(os.path.join(self.dir, 'app.whittled.toml'))
        self.assertEqual(answer.count(b'ttl'), 2, out)
        self.assertNotIn(b'pool', answer, out)

    def test_a_line_number_of_another_file_named_in_the_message_holds_nothing(self):
        # the known-bad for the rule above: `rules.py, line 2` is a line of the program's own file, not the input's,
        # so the input's line 2 is no place to keep, and the answer is the two bad items alone. Two lines, so the
        # answer has a line 2 of its own (a line past an answer's end pins nothing either way); reading `rules.py`'s
        # line as the input's kept `two` above them
        check = self.write('check.py', 'import sys\nlines = open(sys.argv[1]).read().splitlines()\n'
                                       'if "BAD" in lines and "WORSE" in lines:\n'
                                       '    raise ValueError("rule failed (rules.py, line 2)")\n')
        path = self.write('items.txt', 'alpha one\nbravo two\ncharlie three\nBAD\nWORSE\ndelta four\n')
        code, out = whittle('shrink', path, '--', PY, check, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'items.whittled.txt')).strip(), b'BAD\nWORSE', out)

    def test_a_default_line_past_the_answers_end_is_another_place(self):
        # review of 10517e4: the input's BAD is on line 7; with no [main] section the program reads its own defaults,
        # whose line 40 is bad. Masked, both read `bad value at line N`; a line past an answer's end matched any N,
        # so an empty answer was verified and called a failure that does not depend on the input
        check = self.write('check.py', 'import sys\nlines = open(sys.argv[1]).read().splitlines()\n'
                                       'for i, line in enumerate(lines, 1):\n'
                                       '    if "BAD" in line:\n'
                                       '        sys.exit(f"settings error: bad value at line {i}")\n'
                                       'if "[main]" not in lines:\n'
                                       '    sys.exit("settings error: bad value at line 40")\n')
        path = self.write('app.ini', '[main]\nname = demo\nport = 8080\nhost = example\nmode = fast\nlevel = 3\n'
                                     'key = BAD\nuser = me\n')
        code, out = whittle('shrink', path, '--', PY, check, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('does not depend on the input', out)
        self.assertIn(b'BAD', read(os.path.join(self.dir, 'app.whittled.ini')), out)

    def test_a_json_error_at_a_line_still_shrinks_and_verifies(self):
        # json names only where it stopped (`line 41 column 7`): the answer keeps a word of that line, and is small
        loader = self.write('load.py', 'import json, sys\njson.loads(open(sys.argv[1]).read())\n')
        rows = [f'    {{\n      "name": "n{i}",\n      "price": {i},\n      "qty": {2 * i}\n    }}' for i in range(12)]
        rows[7] = rows[7].replace('"price": 7,', '"price": 7')  # the next line, `"qty": 14`, is where it stops
        path = self.write('doc.json', '{\n  "items": [\n' + ',\n'.join(rows) + '\n  ]\n}\n')
        code, out = whittle('shrink', path, '--', PY, loader, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target', out)
        answer = read(os.path.join(self.dir, 'doc.whittled.json'))
        self.assertLess(len(answer), 40, out)
        self.assertIn(b'qty', answer, out)  # the word after the missing comma, where json stopped

    def test_a_line_the_message_names_that_counts_no_input_does_not_pin_the_answer(self):
        # review of 92f256a: a program that names a line of its own settings failed the same for every input, but the
        # input's line 3 was kept as the place, so the answer was 3 lines and not "does not depend on the input"
        script = self.write('load.py', 'import sys\nopen(sys.argv[1]).read()\n'
                                       'raise ValueError("bad setting (at line 3, column 1)")\n')
        path = self.write('items.txt', 'alpha one\nbravo two\ncharlie three\ndelta four\necho five\n')
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('does not depend on the input', out)
        self.assertEqual(read(os.path.join(self.dir, 'items.whittled.txt')), b'', out)

    def test_diff_says_what_tells_apart_an_error_that_reads_as_the_target(self):
        # review of 92f256a: BAD minus the answer (`ttl`'s duplicate) fails at the other duplicate key, a message that
        # reads as the target's; the verdict listed it as failing "another way" with the target's own words
        loader = self.write('load.py', self.DUPLICATE_KEYS)
        good = '# settings\ntitle = "inventory"\n\n[cache]\nenabled = true\nttl = 60\n\n[database]\npool = 5\n'
        bad = good.replace('ttl = 60\n', 'ttl = 60\nttl = 120\n').replace('pool = 5\n', 'pool = 5\npool = 10\n')
        code, out = whittle('diff', self.write('good.toml', good), self.write('bad.toml', bad), '--', PY, loader, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('+ ttl = 120', out)
        self.assertRegex(out, r'BAD - these fails another way: exit 1: ValueError: Cannot overwrite a value \(at line N, '
                              r'column N\) in <module> \(load\.py:\d+\) \(at another line\)')

    @unittest.skipIf(os.name == 'nt', 'on Windows only a run that hangs has its tree killed')
    def test_what_a_run_leaves_in_the_background_is_killed(self):
        mark = os.path.join(self.dir, 'mark')
        code, out = whittle('check', '--runs', '2', '--', 'sh', '-c', f'(sleep 2; touch {shlex.quote(mark)}) & exit 0')
        self.assertEqual(code, 0, out)
        time.sleep(3)
        self.assertFalse(os.path.exists(mark), 'a process a run started in the background outlived the run')

    @unittest.skipIf(sys.platform == 'darwin', 'macOS has no subreaper to bring such a process back (README, Limits)')
    def test_a_child_that_leaves_its_process_group_is_killed_too(self):
        # Linux: a run's `setsid x &` and a double-fork daemon are outside its process group, and 26 of
        # 26 outlived the search; Windows: a run's `cmd /c start /b` child outlived its run (taskkill ran only on a
        # run that hung, and found no tree once the parent had ended). The first run starts a child that writes its
        # mark 0.6 s later and ends at once; the second run takes 1.2 s, so a child that outlives its run writes the
        # mark while whittle still runs (at whittle's end a job is closed anyway). The cases run side by side.
        later = 'import pathlib, sys, time; time.sleep(0.6); pathlib.Path(sys.argv[1]).write_text("x")'
        starter = self.write('starter.py', (
            'import os, subprocess, sys, time\ncount = sys.argv[1] + ".n"\n'
            'n = int(open(count).read()) + 1 if os.path.exists(count) else 1\nopen(count, "w").write(str(n))\n'
            'if n > 1:\n    time.sleep(1.2)\n    sys.exit()\n'
            f'later = [sys.executable, "-c", {later!r}, sys.argv[1]]\n'
            'if sys.argv[2] == "start":\n    subprocess.Popen(["cmd", "/c", "start", "/b"] + later)\n'
            'elif sys.argv[2] == "setsid":\n    subprocess.Popen(later, start_new_session=True)\n'
            'elif sys.argv[2] == "bare":  # its environment emptied: no mark of its run\n'
            '    subprocess.Popen(later, start_new_session=True, env={})\n'
            'else:  # a daemon\'s double fork\n    if os.fork() == 0:\n        os.setsid()\n'
            '        if os.fork() == 0:\n            os.execv(later[0], later)\n        os._exit(0)\n'))
        hows = ['start'] if os.name == 'nt' else ['setsid', 'daemon', 'bare']
        marks = [os.path.join(self.dir, f'mark-{how}') for how in hows]
        procs = [subprocess.Popen([PY, WHITTLE, 'check', '--runs', '2', '-j', '1', '--', PY, starter, mark, how],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for how, mark in zip(hows, marks)]
        for proc in procs:
            out = proc.communicate(timeout=120)[0].decode('utf-8', 'replace')
            self.assertEqual(proc.returncode, 0, out)
        time.sleep(0.8)
        self.assertEqual([mark for mark in marks if os.path.exists(mark)], [], 'a process a run left outlived the run')

    @unittest.skipIf(os.name == 'nt', 'Windows cannot send SIGTERM or SIGHUP (TerminateProcess is not a signal)')
    def test_sigterm_or_sighup_to_whittle_cleans_up_like_ctrl_c(self):
        # only Ctrl-C was handled: SIGTERM (exit 143) or SIGHUP (129) mid-search left the work folder in
        # /tmp, and runs that hang, each in its own session, went on with no one to end them
        hang = self.write('hang.py', 'import os, signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                                     'open(sys.argv[2], "a").write(f"{os.getpid()}\\n")\n'
                                     'if "BOOM" in open(sys.argv[1]).read():\n    time.sleep(600)\nsys.exit(1)\n')
        path = self.write('in.txt', ''.join(f'line {i}\n' for i in range(200)) + 'BOOM\n')
        cases = []

        def end_runs_left():  # if whittle failed this test, its runs (which ignore SIGTERM) must not outlive it
            for _, _, pids, _ in cases:
                for pid in (read(pids).split() if os.path.exists(pids) else []):
                    with contextlib.suppress(OSError):
                        os.kill(int(pid), signal.SIGKILL)
        self.addCleanup(end_runs_left)
        for number, name in ((signal.SIGTERM, 'SIGTERM'), (signal.SIGHUP, 'SIGHUP')):  # side by side
            temp, env = os.path.join(self.dir, f'temp-{name}'), dict(os.environ, TMPDIR=os.path.join(self.dir, f'temp-{name}'))
            pids = os.path.join(self.dir, f'pids-{name}')
            os.makedirs(temp)
            cases.append((number, temp, pids, subprocess.Popen(
                [PY, WHITTLE, 'shrink', path, '-j', '2', '--', PY, hang, '{}', pids], env=env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True)))
        for number, temp, pids, proc in cases:
            deadline = time.monotonic() + 30
            # the first run, which times the original, starts alone and hangs (no timeout is set yet): no second run
            # ever starts, so a wait for two pids always ran out its 30 s (61 s for the two cases). Any run's pid will do.
            while not (os.path.exists(pids) and read(pids).split()) and time.monotonic() < deadline:
                time.sleep(0.1)
        time.sleep(0.5)
        for number, temp, pids, proc in cases:
            proc.send_signal(number)
        for number, temp, pids, proc in cases:
            out = proc.communicate(timeout=30)[0].decode('utf-8', 'replace')
            self.assertEqual(proc.returncode, 128 + number, out)
            self.assertNotIn('Traceback', out)
        time.sleep(0.5)
        for number, temp, pids, proc in cases:
            self.assertEqual(os.listdir(temp), [], number)
            self.assertFalse([pid for pid in read(pids).split() if alive(int(pid))], 'a run outlived whittle')

    @unittest.skipIf(os.name == 'nt', 'a closed stdout (`>&-`) is a POSIX shell thing')
    def test_a_closed_stdout_is_no_traceback(self):
        # stdout closed at the start: sys.stdout is None, and sys.stdout.reconfigure gave a traceback
        path = self.write('in.txt', 'a\nb\nBOOM\n')
        done = subprocess.run(['sh', '-c', 'exec "$@" >&-', 'sh', PY, WHITTLE, 'shrink', path, '--', PY,
                               fixture('contains.py'), '{}', 'BOOM'], capture_output=True, timeout=120)
        self.assertNotIn(b'Traceback', done.stderr)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'BOOM')

    def test_a_reader_that_leaves_early_is_no_traceback(self):
        # `whittle ... | head -n 1`, `| true`: the reader of stdout is gone before whittle prints; the flush at the end
        # raised (BrokenPipeError, on Windows OSError EINVAL): a traceback and exit 120, in no row of the exit codes
        path = self.write('in.txt', 'a\nb\nBOOM\n')
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc.stdout.close()  # the reader leaves at once
        said = proc.stderr.read()
        proc.wait(timeout=120)
        self.assertNotIn(b'Traceback', said)
        self.assertNotIn(b'Exception ignored', said)
        self.assertEqual(proc.returncode, 0, said)  # the answer is verified, read or not
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'BOOM')
        self.assertEqual(read(path), b'a\nb\nBOOM\n')

    def test_an_error_after_a_flood_is_seen_in_bounded_time(self):
        start = time.monotonic()
        code, out = whittle('check', '--runs', '2', '--', PY, fixture('flood.py'))
        self.assertIn('2x  exit 1: RuntimeError: after the flood in explode', out)
        self.assertLess(time.monotonic() - start, 30)


def needs(*tools):
    """Skip a test whose fixture runs on a tool that is not installed here (node, javac, java)."""
    missing = [tool for tool in tools if not shutil.which(tool)]
    return unittest.skipIf(missing, f'{", ".join(missing)} not installed')


DRIFTS = ("import os, sys\ndata = open(sys.argv[1], 'rb').read()\nlog = sys.argv[2]\n"
          "seen = open(log).read().split().count(data.hex()) if os.path.exists(log) else 0\n"
          "open(log, 'a').write(data.hex() + '\\n')\nif b'BAD' in data:\n"
          "    raise ValueError(repr(('first' if seen < 2 or data == b'x\\nBAD\\ny\\n' else 'later')\n"
          "                          + ' of the runs of this input, at length 41+'))\n")
#   fails on BAD with one message for the first 2 runs of an input and another, as long, for the later ones; the
#   original (x BAD y) always with the first: whittle runs it again before a second search, to see that it holds


COLUMNS = ("import secrets, sys\nlines = open(sys.argv[1]).read().split()\n"
           "meta = dict(line.split('=', 1) for line in lines if '=' in line)\n"
           "raise KeyError('currency' if 'currency' not in meta else f'the header row has no qty column (request {secrets.token_urlsafe(30)})')\n")
#   two bugs on one line: no currency (`KeyError: 'currency'`), else a long message with a random part no two runs share
ORDER = ("import os, sys\ndata = open(sys.argv[1], 'rb').read()\nlog = sys.argv[2]\n"
         "seen = open(log).read().split().count(data.hex()) if os.path.exists(log) else 0\n"
         "open(log, 'a').write(data.hex() + '\\n')\n"
         "raise KeyError('currency' if b'currency=' not in data else ('one' if seen < 3 else 'another') + ' order of the columns the header row lacks')\n")
#   the same two bugs; the long message is the same for the first 3 runs of an input, then another


class FormatShrinkTest(CliTest):
    """Held-out tester 7 (2026-12-19): on e3c1732 each of these shrank to another bug (most often 0 bytes) or stalled,
    and said "verified"; the formats are those of real programs (tests/fixtures)."""

    def shrink(self, name, data, *command, options=()):
        """Shrink a new file `name` holding `data`; return (exit code, output, the answer's bytes)."""
        path = self.write(name, data)
        code, out = whittle('shrink', path, *options, '--', *command)
        stem, ext = os.path.splitext(path)
        return code, out, read(f'{stem}.{"whittled" if code == 0 else "unverified"}{ext}')  # the name says which

    def test_a_custom_exception_keeps_its_bug(self):
        code, out, answer = self.shrink('balances.txt', '100\n200\n-50\n400\n', PY, fixture('balances.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: NegativeBalance: negative balance not allowed: -N in validate', out)
        self.assertEqual(answer, b'-50')  # not 0 bytes, where EmptyPayload is raised

    @needs('node')
    def test_a_javascript_error_keeps_its_bug(self):
        code, out, answer = self.shrink('ledger.csv', 'id,amount\n1,100\n2,100\n3,-50\n4,200\n', 'node',
                                        fixture('ledger.js'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: Error: Negative amount forbidden by ledger rule in validateCsv', out)
        self.assertEqual(answer, b'id,amount\n,-50')

    @needs('node')
    def test_a_node_assertion_keeps_its_message(self):
        code, out, answer = self.shrink('balances.txt', '100\n200\n-50\n400\n', 'node', fixture('assert.js'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('AssertionError [ERR_ASSERTION]: Amount must be non-negative', out)
        self.assertEqual(answer, b'-')

    @needs('javac', 'java')
    def test_a_java_exception_keeps_its_message(self):
        subprocess.run(['javac', '-d', self.dir, fixture('Inventory.java')], check=True)
        code, out, answer = self.shrink('inv.csv', 'sku,qty\nA1,10\nA2,10\nBAD,-9\n', 'java', '-cp', self.dir,
                                        'Inventory', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('IllegalArgumentException: Negative inventory quantity prohibited in Inventory.process', out)
        self.assertEqual(answer, b'sku,qty\n-')

    def test_a_shrink_keeps_the_cause_of_a_chained_exception(self):
        code, out, answer = self.shrink('c2.txt', 'ok\nZERO\n', PY, fixture('chained.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('(from ZeroDivisionError: division by zero)', out)
        self.assertEqual(answer, b'ZERO')  # not 0 bytes, which fails from a KeyError

    def test_a_message_of_several_lines_keeps_its_reason(self):
        rows = ',\n'.join(f'  {{"tax": {-3 if i == 1 else 5}}}' for i in range(2))
        code, out, answer = self.shrink('doc.json', f'{{"rows": [\n{rows}\n]}}\n', PY, fixture('schema.py'), '{}',
                                        options=('--max-runs', '30'))  # which bug is kept is the point, not the size
        self.assertEqual(code, 0, out)
        self.assertIn('Schema validation failed: - rows[N].tax must be >= N', out)
        self.assertRegex(answer, rb'"tax": ?-3')  # e3c1732: 0 bytes, which fails with `document is empty`

    def test_a_linter_keeps_its_error_not_its_count(self):
        code, out, answer = self.shrink('src.js', 'const a = 1;\n' * 5 + "eval('1+1');\n", PY, fixture('lint.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(answer, b'eval(')

    def test_a_rustc_error_keeps_what_it_prints_under_it(self):
        code, out, answer = self.shrink('prog.rs', 'fn helper() {}\nfn main() { let x = BAD_FLOAT; }\n', PY,
                                        fixture('rustc.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(answer, b'BAD_FLOAT')

    def test_an_exit_status_in_a_message_keeps_a_crash_apart(self):
        code, out, answer = self.shrink('ice.txt', 'line1\nline2\nSEGFAULT_TRIGGER\nline3\n', PY, fixture('run_tool.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('returned non-zero exit status 99.', out)
        self.assertEqual(answer, b'SEGFAULT_TRIGGER')  # not 0 bytes: the tool's usage error, exit status 2

    def test_an_id_in_a_message_does_not_stall_a_shrink(self):
        code, out, answer = self.shrink('prices.txt', '10\n20\n-1\n30\n', PY, fixture('digest.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(answer, b'-')  # it stalled at 100 %: every candidate's hash read as another failure
        code, out = whittle('check', '--runs', '3', '--', PY, '-c', "import secrets; raise RuntimeError('trace ' + "
                            "secrets.token_hex(6) + ' failed')")
        self.assertEqual(code, 0, out)
        self.assertIn('3x  exit 1: RuntimeError: trace N failed', out)

    def test_a_check_run_slow_for_a_moment_is_not_a_flaky_failure(self):
        # under load (a suite on a busy WSL) one check run of a 0.05 s script went past the 1.2 s timeout whittle had
        # set itself, and an answer that fails every time was called flaky: NOT verified 2/3
        marker = os.path.join(self.dir, 'slept')
        code, out, answer = self.shrink('items.txt', 'a' * 20 + 'BAD' + 'b' * 20, PY, fixture('slow_once.py'), '{}',
                                        marker)
        self.assertTrue(os.path.exists(marker), out)  # the slow run happened
        self.assertEqual(code, 0, out)
        self.assertIn('fails as the target in 3/3 runs', out)
        self.assertEqual(answer, b'BAD')

    def test_a_quoted_input_shrinks_to_its_culprit(self):
        for style in ('straight', 'curly', 'backtick'):
            code, out, answer = self.shrink(f'{style}.txt', 'a' * 20 + 'BAD' + 'b' * 20, PY, fixture('quoted.py'),
                                            style, '{}')
            self.assertEqual(code, 0, out)
            self.assertEqual(answer, b'BAD', style)  # e3c1732: straight quotes stopped at 41 bytes, others kept more

    def test_an_escaped_quote_inside_a_quoted_input_still_shrinks(self):
        # repr(t) wraps in '...' and escapes inner ' as \' when t contains both ' and "; before, it stalled at 55 bytes
        script = self.write('escq.py', "import sys\nt = open(sys.argv[1]).read()\n"
                                       "if 'BAD' in t: raise ValueError(f'bad payload: {t!r}')\n")
        code, out, answer = self.shrink('escq.txt', 'x' * 50 + "'" + 'BAD' + '"' + 'y' * 50, PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(answer, b'BAD')

    def test_a_linter_with_two_errors_keeps_the_first(self):
        # ESLint output with two errors previously took the last error (debugger) instead of the first (eval)
        script = self.write('lint2.py',
                            'import sys\np = sys.argv[1]\nt = open(p, encoding="utf-8").read()\nerrs = []\n'
                            'if not t.strip(): errs.append((1, 1, "Empty source file", "no-empty-file"))\n'
                            'else:\n'
                            '    for n, l in enumerate(t.splitlines(), 1):\n'
                            '        if "eval(" in l: errs.append((n, l.index("eval(") + 1, "eval can be harmful", "no-eval"))\n'
                            '        if "debugger" in l: errs.append((n, l.index("debugger") + 1, "Unexpected \'debugger\' statement", "no-debugger"))\n'
                            'if errs:\n    sys.stdout.reconfigure(encoding="utf-8")\n    print(p)\n'
                            '    for n, c, m, r in errs: print(f"  {n}:{c}  error  {m}  {r}")\n'
                            '    print(f"\\n\\u2716 {len(errs)} problems ({len(errs)} errors, 0 warnings)")\n    sys.exit(1)\n')
        code, out, answer = self.shrink('app.js', 'const x = 1;\neval("x + 1");\nconst y = 2;\ndebugger;\n', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: error: eval can be harmful  no-eval', out)
        self.assertEqual(answer, b'eval(')

    def test_an_elixir_custom_exception_keeps_its_bug(self):
        # ** (NegativeBalance) with indented Elixir stack frames previously collapsed to the last frame and shrank to 0 B
        script = self.write('ex.py',
                            'import sys\nt = open(sys.argv[1], encoding="utf-8").read().strip()\n'
                            'if not t:\n    sys.stderr.write("** (EmptyPayload) file has zero rows\\n    balances.exs:5: Balances.validate/1\\n    balances.exs:12: (file)\\n")\n    sys.exit(1)\n'
                            'for l in t.splitlines():\n    if l.strip().startswith("-"):\n'
                            '        sys.stderr.write(f"** (NegativeBalance) negative balance not allowed: {l.strip()}\\n    balances.exs:8: Balances.validate/1\\n    balances.exs:12: (file)\\n")\n'
                            '        sys.exit(1)\n')
        code, out, answer = self.shrink('ledger.txt', '100\n250\n-50\n400\n', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('NegativeBalance: negative balance not allowed: -N in Balances.validate/1', out)
        self.assertIn(b'-', answer)

    def test_a_python_message_with_a_blank_line_keeps_its_bug(self):
        # a blank line inside a Python exception message dropped the detail below it and shrank to 0 bytes
        script = self.write('v.py',
                            'import json, sys\nt = open(sys.argv[1], encoding="utf-8").read()\n'
                            'if not t.strip(): raise ValueError("Schema validation failed:\\n\\n  - document is empty")\n'
                            'for i, item in enumerate(json.loads(t).get("items", [])):\n'
                            '    if item.get("fee", 0) < 0:\n'
                            '        raise ValueError(f"Schema validation failed:\\n\\n  - items[{i}].fee must be >= 0")\n')
        data = '{"items": [\n  {"fee": 10},\n  {"fee": -3}\n]}\n'
        code, out, answer = self.shrink('inv.json', data, PY, script, '{}', options=('--max-runs', '30'))
        self.assertEqual(code, 0, out)
        self.assertIn('Schema validation failed: - items[N].fee must be >= N', out)
        self.assertRegex(answer, rb'"fee": ?-3')

    def test_a_message_over_a_blank_line_keeps_its_bug_in_any_wording(self):
        # no colon before the blank line, the reason at the margin after it; the empty input raised the
        # same first line with another reason, and the shrink answered 0 bytes, "verified"
        conf = ''.join(f'key{i}=v{i}\n' for i in range(20)) + 'port=-1\n' + ''.join(f'opt{i}=x\n' for i in range(8))
        for first, bad, empty in (('Invalid configuration', 'port: must be positive', 'host: missing'),
                                  ('Rejected', 'the port is below one', 'nothing to check')):
            script = self.write('val.py', 'import sys\nclass ConfigError(Exception): pass\n'
                                          'text = open(sys.argv[1], encoding="utf-8").read()\n'
                                          f'if not text.strip(): raise ConfigError({first + chr(10) * 2 + empty!r})\n'
                                          'for line in text.splitlines():\n'
                                          f'    if line.startswith("port=-"): raise ConfigError({first + chr(10) * 2 + bad!r})\n')
            code, out, answer = self.shrink('app.env', conf, PY, script, '{}')
            self.assertEqual(code, 0, out)
            self.assertLessEqual(len(answer), 8, out)
            self.assertIn(bad, subprocess.run([PY, script, os.path.join(self.dir, 'app.whittled.env')],
                                              capture_output=True, text=True).stderr)

    def test_an_answer_that_fails_on_another_key_is_searched_again(self):
        data = ''.join(f'n{i}={i}\n' for i in range(3)) + 'alpha_' + 'k' * 40 + '=1\n'
        code, out, answer = self.shrink('in.txt', data, PY, fixture('keys.py'), '{}', options=('--max-runs', '40'))
        self.assertEqual(code, 0, out)
        self.assertIn("0 bytes fail as the target by its fingerprint, but with another whole error:\n"
                      f"  original: exit 1: ValueError: bad entry 'beta_{'k' * 40}' in <module> (keys.py:8)\n"
                      f"  answer:   exit 1: ValueError: bad entry 'alpha_{'k' * 40}' in <module> (keys.py:8)\n"  # as printed (masked, it read <in>)
                      'so whittle searches again from the start, comparing whole errors', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertNotIn('an empty input fails the same way', out)
        self.assertIn(b'alpha_' + b'k' * 40 + b'=', answer)  # it fails on beta only while alpha is there
        self.assertLessEqual(int(re.search(r'in (\d+) runs', out)[1]), 40)  # the second search is inside --max-runs

    def test_an_answer_failing_on_another_key_the_input_names_is_searched_again(self):
        # as above, with the other key named once in the input: both keys read <in> in the whole error, so the
        # 0-byte answer (failing on alpha_k...) was verified; an <in> must now be what is left of the target's copy
        key = 'k' * 40
        data = ''.join(f'n{i}={i}\n' for i in range(3)) + f'alpha_{key}=1\nsee=beta_{key}\n'
        code, out, answer = self.shrink('in.txt', data, PY, fixture('keys.py'), '{}', options=('--max-runs', '40'))
        self.assertEqual(code, 0, out)
        self.assertIn('0 bytes fail as the target by its fingerprint, but with another whole error', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(f'alpha_{key}='.encode(), answer)

    def test_an_unquoted_echo_of_the_input_is_not_searched_again(self):
        # the signature keeps the first 120 characters of a message, here all prose; the strict fingerprint keeps all
        # of it, the echo too, whose words it reads as <in> as they were copied from the input: BAD matches in full
        script = self.write('echo.py', "import sys\nt = open(sys.argv[1]).read()\n"
                                       "if 'BAD' in t: raise ValueError('see the log for details; ' * 6 + t)\n")
        code, out, answer = self.shrink('in.txt', 'a' * 60 + 'BAD' + 'b' * 60, PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('another whole error', out)
        self.assertEqual(answer, b'BAD')

    def test_a_whole_error_that_changes_between_runs_is_not_compared(self):
        # a random token of 54 characters in the message: <str> in the signature, kept whole in the strict fingerprint,
        # which then matches no other run; the first runs show it, and only the signature is compared
        script = self.write('token.py', "import secrets, sys\nif 'BAD' in open(sys.argv[1]).read():\n"
                                        "    raise ValueError(repr(secrets.token_urlsafe(40)))\n")
        code, out, answer = self.shrink('in.txt', 'x\nBAD\ny\n', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith('the whole error changes from run to run, so only its fingerprint is compared\n'
                                       'target:'), out)  # seen in the first runs, not only before a second search
        self.assertEqual(answer, b'BAD')

    def test_a_whole_error_that_changes_between_runs_still_tells_a_key_apart(self):
        # without the whole error, same()'s <str> took any quoted text: `KeyError: <str>` (a long message holding a
        # random request id) took the 0-byte answer's `KeyError: 'currency'`, another bug, and said verified
        script = self.write('cols.py', COLUMNS)
        code, out, answer = self.shrink('sheet.txt', 'name=shop\ncurrency=EUR\ncols:sku,name\n', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('the whole error changes from run to run, so only its fingerprint is compared', out)
        self.assertEqual(answer, b'currency=')

    def test_a_whole_error_that_changes_only_after_the_first_runs_is_dropped_too(self):
        # three runs can agree by chance (a set's order in a message); whittle runs the original again before its
        # second search, sees the whole error change, and compares fingerprints exactly instead
        script, log = self.write('order.py', ORDER), self.state('seen.log')
        # --in-place: a copy is the original's 4th run, whose whole error differs, and so is a sibling
        code, out, answer = self.shrink('sheet.txt', 'name=shop\ncurrency=EUR\n', PY, script, '{}', log,
                                        options=('-j', '1', '--in-place'))
        self.assertEqual(code, 0, out)
        self.assertIn("0 bytes fail as the target by its fingerprint, but not exactly:\n  original: exit 1: KeyError: "
                      "'one order", out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(answer, b'currency=')

    def test_an_answer_whose_whole_error_differs_again_is_not_verified(self):
        script, log = self.write('drifts.py', DRIFTS), self.state('seen.log')
        code, out, _ = self.shrink('in.txt', 'x\nBAD\ny\n', PY, script, '{}', log, options=('--runs', '2', '-j', '1'))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count('but with another whole error'), 2, out)  # the first answer, then the second one
        self.assertIn("NOT verified: the answer fails as the target by its fingerprint in 2/2 runs, but with another whole "
                      "error:\n  original: exit 1: ValueError: 'first of the runs", out)
        self.assertNotIn('\nverified', out)


class ToolOutputCliTest(CliTest):
    """End to end, failures as real tools print them: several failing tests, a compiler's first error, a long
    missing key, the same exception on another line, a tool that takes only the file's own name; and the line that
    says what was compared when no message was read."""

    def test_test_runner_shrink_keeps_the_first_failing_test_and_its_error(self):
        # 1. unittest with several failing tests: removing "items" changes test_row_1 from ValueError
        # to KeyError; the first failing test is the target, test_row_2's AssertionError may go
        rows = [{'items': [1], 'expect': 1}, {'items': ['abc'], 'expect': 0}, {'items': [5], 'expect': 1}]
        path = self.write('rows.json', json.dumps(rows))
        ut = self.write('test_ut.py',
                        'import json, sys, unittest\n'
                        'ROWS = json.load(open(sys.argv.pop(1)))\n'
                        'class T(unittest.TestCase): pass\n'
                        'for i, r in enumerate(ROWS):\n'
                        '    def make(row):\n'
                        '        def t(self): self.assertEqual(sum(int(x) for x in row["items"]), row["expect"])\n'
                        '        return t\n'
                        '    setattr(T, f"test_row_{i}", make(r))\n'
                        'unittest.main()\n')
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--max-runs', '25', '--', PY, ut, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('(failures=', out)
        ans = os.path.join(self.dir, 'rows.whittled.json')
        run_ans = subprocess.run([PY, ut, ans], capture_output=True, text=True)
        self.assertIn('ValueError:', run_ans.stderr, out + '\n' + run_ans.stderr)
        self.assertNotIn('KeyError:', run_ans.stderr, out + '\n' + run_ans.stderr)
        self.assertNotIn('AssertionError:', run_ans.stderr, out + '\n' + run_ans.stderr)
        self.assertIn('verified', out)
        self.assertNotIn('NOT verified', out)

        # 2. output like cargo test's: a random thread id and a summary line
        cargo_sim = self.write('cargo_sim.py',
                               'import random, sys\ntid = random.randint(10000, 99999)\n'
                               'lines = [l for l in open(sys.argv[1]).read().splitlines() if l.strip()]\n'
                               'for i, l in enumerate(lines):\n'
                               '    if ";" not in l:\n'
                               '        print(f"---- tests::all_cases stdout ----\\n\\nthread \'tests::all_cases\' ({tid}) panicked at src/lib.rs:17:44:\\ncalled `Option::unwrap()` on a `None` value\\n\\nfailures:\\n    tests::all_cases\\nerror: test failed, to rerun pass `--lib`")\n'
                               '        sys.exit(101)\n'
                               '    a, b = l.split(";", 1)\n'
                               '    if a.strip() != b.strip():\n'
                               '        print(f"---- tests::all_cases stdout ----\\n\\nthread \'tests::all_cases\' ({tid}) panicked at src/lib.rs:18:13:\\nassertion `left == right` failed: case {i}\\n  left: 9\\n right: 1\\n\\nfailures:\\n    tests::all_cases\\nerror: test failed, to rerun pass `--lib`")\n'
                               '        sys.exit(101)\n')
        c_in = self.write('cases.txt', '1;1\n9;1\n')
        code, out = whittle('shrink', c_in, '-j', '4', '--runs', '2', '--', PY, cargo_sim, '{}')
        self.assertEqual(code, 0, out)
        ans_c = read(os.path.join(self.dir, 'cases.whittled.txt')).decode()
        self.assertIn(';', ans_c, out)  # must NOT drift to unwrap(None) on a line without ';'

        # 3. output like node --test's: durations that vary from run to run
        nt_sim = self.write('nt_sim.py',
                            'import json, random, sys\nsys.stdout.reconfigure(encoding="utf-8")\n'
                            'cases = json.load(open(sys.argv[1]))\nfails = []\n'
                            'for i, c in enumerate(cases):\n'
                            '    s = sum(c["items"])\n'
                            '    if s != c.get("expect"):\n'
                            '        fails.append((i, f"{s} !== {c.get(\'expect\', \'undefined\')}"))\n'
                            'if fails:\n'
                            '    print("\\u2716 failing tests:\\n")\n'
                            '    for i, msg in fails:\n'
                            '        d = f"{random.uniform(0.1, 9.9):.4f}ms"\n'
                            '        print(f"test at sum.test.js:11:3\\n\\u2716 case {i} ({d})\\n  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:\\n  \\n  {msg}\\n  \\n      at TestContext.<anonymous> (sum.test.js:12:12)\\n")\n'
                            '    sys.exit(1)\n')
        nt_in = self.write('nt.json', json.dumps([{'items': [1], 'expect': 1}, {'items': [2], 'expect': 1}]))
        code, out = whittle('shrink', nt_in, '-j', '4', '--runs', '2', '--max-runs', '25', '--', PY, nt_sim, '{}')
        self.assertEqual(code, 0, out)
        ans_nt = json.loads(read(os.path.join(self.dir, 'nt.whittled.json')))
        self.assertEqual(len(ans_nt), 2, out)  # case 1 must still be case 1, not case 0 with undefined

    def test_compiler_shrink_rejects_a_new_plain_error_before_the_target(self):
        # like cargo build / rustc: a new syntax error without a code, printed before E0425, must be rejected
        sim = self.write('cargo_build_sim.py',
                         'import sys\nsrc = open(sys.argv[1]).read()\nerrs = []\n'
                         'if "fn one(s: &str)" not in src:\n'
                         '    errs.append("error: expected one of `:`, `@`, or `|`, found `)`\\n --> src/lib.rs:1:11\\n")\n'
                         'if "missing_symbol_name" in src:\n'
                         '    errs.append("error[E0425]: cannot find value `missing_symbol_name` in this scope\\n --> src/lib.rs:2:10\\n  |\\n  | ^^^ not found in this scope\\n")\n'
                         'if errs:\n'
                         '    sys.stderr.write("\\n".join(errs) + f"\\nerror: could not compile `orders` due to {len(errs)} previous errors\\n")\n'
                         '    sys.exit(101)\n')
        rs = self.write('orders.rs', 'fn helper() {}\nfn one(s: &str) {\n    let x = missing_symbol_name;\n}\n')
        code, out = whittle('shrink', rs, '-j', '4', '--runs', '2', '--', PY, sim, '{}')
        self.assertEqual(code, 0, out)
        ans = read(os.path.join(self.dir, 'orders.whittled.rs')).decode()
        self.assertIn('fn one(s: &str)', ans, out)
        self.assertIn('missing_symbol_name', ans, out)

    def test_missing_key_of_any_length_stays_intact_when_shrinking(self):
        # a 55-character missing key that is in the input must stay exact, never shrink to "" or "s"
        long_key = 'settings.notifications.email.digest.frequency.daily.now'
        prog = self.write('i18n.py',
                          'import json, sys\nMSGS = {"ok": "OK"}\n'
                          'for p in json.load(open(sys.argv[1])):\n'
                          '    for k in p["keys"]:\n        _ = MSGS[k]\n')
        data = [{'keys': ['ok']}, {'keys': [long_key]}]
        path = self.write('pages.json', json.dumps(data))
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--max-runs', '40', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        ans = json.loads(read(os.path.join(self.dir, 'pages.whittled.json')))
        self.assertEqual(ans, [{'keys': [long_key]}], out)

    def test_same_exception_on_another_line_of_the_program_is_another_failure(self):
        # the outer JSON parse on line 3 and the payload's JSON parse on line 6 are two failures
        prog = self.write('read_feed.py',
                          'import json, sys\n'
                          'raw = open(sys.argv[1], encoding="utf-8").read()\n'
                          'feed = json.loads(raw)\n'
                          'for item in feed["items"]:\n'
                          '    # payload is JSON inside a string\n'
                          '    payload = json.loads(item["payload"])\n')
        feed = {'items': [{'payload': '{}'}, {'payload': '[1,2,]'}]}
        path = self.write('feed.json', json.dumps(feed))
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--max-runs', '35', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        ans = read(os.path.join(self.dir, 'feed.whittled.json'))
        parsed = json.loads(ans)  # outer JSON MUST still be valid (did not drift to line 3!)
        self.assertIn('items', parsed)
        # And when shrinking a Python program itself, its own moving line numbers MUST stay masked!
        prog_in = self.write('bad_prog.py', 'a = 1\nb = 2\nraise ValueError("boom")\n')
        code, out = whittle('shrink', prog_in, '-j', '4', '--runs', '2', '--', PY, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'bad_prog.whittled.py')).strip(), b'raise ValueError("boom")')

    def test_saved_answer_is_verified_and_keeps_original_name_when_tool_needs_it(self):
        # 1. a tool that needs the exact file name Orders.java (like javac)
        javac_sim = self.write('javac_sim.py',
                               'import os, sys\np = sys.argv[1]\n'
                               'if os.path.basename(p) != "Orders.java":\n'
                               '    sys.stderr.write(f"{p}:1: error: class Orders is public, should be declared in a file named Orders.java\\n")\n'
                               '    sys.exit(1)\n'
                               'if "BAD_SYM" in open(p).read():\n'
                               '    sys.stderr.write(f"{p}:3: error: cannot find symbol BAD_SYM\\n")\n'
                               '    sys.exit(1)\n')
        j_in = self.write('Orders.java', 'public class Orders {\n  int x = BAD_SYM;\n}\n')
        # --in-place: copied alone, the error line may name the run folder, which reads as another line
        code, out = whittle('shrink', j_in, '-j', '4', '--runs', '2', '--in-place', '--', PY, javac_sim, '{}')
        self.assertEqual(code, 0, out)
        saved = os.path.join(self.dir, 'Orders.whittled', 'Orders.java')
        self.assertTrue(os.path.isfile(saved), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'Orders.whittled.java')), out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        check_run = subprocess.run([PY, javac_sim, saved], capture_output=True, text=True)
        self.assertIn('cannot find symbol BAD_SYM', check_run.stderr)

        # 2. a tool that rejects a '.' in the file's stem (like rustc)
        rustc_sim = self.write('rustc_sim.py',
                               'import os, sys\np = sys.argv[1]\nstem = os.path.splitext(os.path.basename(p))[0]\n'
                               'if "." in stem:\n'
                               '    sys.stderr.write(f"error: invalid character \'.\' in crate name: `{stem}`\\n")\n'
                               '    sys.exit(101)\n'
                               'if "BAD_SYM" in open(p).read():\n'
                               '    sys.stderr.write("error[E0425]: cannot find value `BAD_SYM` in this scope\\n")\n'
                               '    sys.exit(101)\n')
        r_in = self.write('orders.rs', 'fn ok() {}\nfn bad() { let x = BAD_SYM; }\n')
        code, out = whittle('shrink', r_in, '-j', '4', '--runs', '2', '--', PY, rustc_sim, '{}')
        self.assertEqual(code, 0, out)
        saved_r = os.path.join(self.dir, 'orders.whittled', 'orders.rs')
        self.assertTrue(os.path.isfile(saved_r), out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        self.assertIn('E0425', subprocess.run([PY, rustc_sim, saved_r], capture_output=True, text=True).stderr)

        # 3. Tool rejecting BOTH .whittled.ext AND .whittled/orig (e.g. rejects '.whittled' anywhere in path) -> NOT verified!
        strict_sim = self.write('strict_sim.py',
                                'import sys\np = sys.argv[1]\n'
                                'if ".whittled" in p:\n'
                                '    sys.stderr.write("error: forbidden path\\n")\n    sys.exit(2)\n'
                                'if "BAD" in open(p).read():\n'
                                '    sys.stderr.write("error: real bug\\n")\n    sys.exit(1)\n')
        s_in = self.write('only.txt', 'ok\nBAD\n')
        code, out = whittle('shrink', s_in, '-j', '4', '--runs', '2', '--', PY, strict_sim, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)

    def test_honesty_net_says_what_was_compared_when_no_message_was_read(self):
        # 1. Silent exit code only (shrink + diff)
        p = self.write('s.txt', 'a\nBAD\n')
        code, out = whittle('shrink', p, '-j', '4', '--runs', '2', '--', PY, '-c',
                            'import sys; sys.exit(1 if "BAD" in open(sys.argv[1]).read() else 0)', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('compared by exit code only', out)
        self.assertIn('verified (by exit code only): fails as the target in 2/2 runs', out)
        g, b = self.write('g.txt', 'a\n'), self.write('b.txt', 'a\nBAD\n')
        code, out = whittle('diff', g, b, '-j', '4', '--runs', '2', '--', PY, '-c',
                            'import sys; sys.exit(1 if "BAD" in open(sys.argv[1]).read() else 0)', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('compared by exit code only', out)
        self.assertIn('verified (by exit code only): GOOD + these fails as the target 2/2', out)
        # 2. Last non-error line only
        code, out = whittle('shrink', self.write('l.txt', 'a\nBAD\n'), '-j', '4', '--runs', '2', '--', PY, '-c',
                            'import sys\nif "BAD" in open(sys.argv[1]).read(): print("step 1\\ndone"); sys.exit(1)', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('compared by exit code and last line only', out)
        self.assertIn('verified (by exit code and last line only): fails as the target in 2/2 runs', out)
        # 3. Runner summary line only
        code, out = whittle('shrink', self.write('m.txt', 'a\nBAD\n'), '-j', '4', '--runs', '2', '--', PY, '-c',
                            'import sys\nif "BAD" in open(sys.argv[1]).read(): print("3 tests failed"); sys.exit(1)', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('compared by exit code and summary line only', out)
        self.assertIn('verified (by exit code and summary line only): fails as the target in 2/2 runs', out)


class DiffTest(CliTest):
    def config(self, key7, key20=20):
        return ''.join(f'key{i} = {key7 if i == 7 else key20 if i == 20 else i}\n' for i in range(30))

    def test_a_change_in_line_ends_only_is_shown_quoted(self):
        # a CRLF line in an LF file was shown as '- b = 2' and '+ b = 2': two lines that read the same
        script = self.write('cr.py', 'import sys\nif b"\\r" in open(sys.argv[1], "rb").read(): raise ValueError("CR")\n')
        code, out = whittle('diff', self.write('good.txt', 'a = 1\nb = 2\nc = 3\n'),
                            self.write('bad.txt', 'a = 1\nb = 2\r\nc = 3\n'), '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("bad.txt:2\n    - 'b = 2\\n'\n    + 'b = 2\\r\\n'\n", out)
        code, out = whittle('diff', self.write('good.txt', 'a = 1\nb = 2\n'), self.write('bad.txt', 'a = 1\nb = 3\n'),
                            '--', PY, fixture('contains.py'), '{}', '3')
        self.assertIn('    - b = 2\n    + b = 3\n', out)  # a change you can see is shown as it is, unquoted

    def test_a_revision_is_read_as_committed(self):
        # held-out attack: git archive leaves out files marked export-ignore (here the test itself: "GOOD fails the
        # same way too") and rewrites export-subst ones; whittle reads the commit byte for byte
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(os.path.join(repo, 'tests'))

        def git(*args):
            return subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid',
                                   '-c', 'core.autocrlf=false', *args], capture_output=True, check=True)
        for name, text in (('.gitattributes', 'tests/** export-ignore\nstamp.txt export-subst\n'),
                           ('stamp.txt', '$Format:%H$\n'), ('lib.py', 'X = 1\n'),
                           ('tests/check.py', 'import sys\nsys.path.insert(0, ".")\nimport lib\n'
                                              'assert open("stamp.txt").read() == "$Format:%H$\\n", "rewritten"\n'
                                              'assert lib.X == 1, "X changed"\n')):
            with open(os.path.join(repo, name), 'w', newline='\n') as f:
                f.write(text)
        git('init', '-q')
        git('add', '.')
        git('commit', '-qm', 'good')
        with open(os.path.join(repo, 'lib.py'), 'w', newline='\n') as f:
            f.write('X = 2\n')
        git('commit', '-qam', 'bad')
        code, out = whittle('diff', 'HEAD~1', 'HEAD', '--', PY, 'tests/check.py', cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn('AssertionError: X changed', out)
        self.assertIn('1 of 1 changes cause it', out)

    def test_a_link_to_a_folder_is_not_entered(self):
        # held-out attack: a junction (mklink /J, no admin needed) pointing back up made the tree walk 31 levels deep
        # (1 of 34 changes), and two of them a tree that never ended; Python does not see a junction as a symlink
        good, bad = os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad')
        for folder, value in ((good, 1), (bad, 2)):
            os.makedirs(folder)
            with open(os.path.join(folder, 'a.py'), 'w') as f:
                f.write(f'x = {value}\n')
        for name in ('loop',):
            link = os.path.join(bad, name)
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', link, bad], capture_output=True, check=True)
            else:
                os.symlink(bad, link)
        self.addCleanup(lambda: [os.rmdir(os.path.join(bad, n)) if os.name == 'nt' else os.remove(os.path.join(bad, n))
                                 for n in ('loop',)])
        check = self.write('check.py', 'import sys\nsys.exit(1 if open("a.py").read() == "x = 2\\n" else 0)\n')
        code, out = whittle('diff', good, bad, '--', PY, check)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 1 changes cause it', out)

    def test_links_and_pipes_a_tree_holds_are_said_to_be_skipped(self):
        # GOOD and BAD differing only in a link (to a failing folder outside, or to nowhere) read "BAD
        # passes in all 3 runs", with no word that whittle copies no link to a folder
        outside = os.path.normpath(self.write('outside/data/x.txt', 'BOOM\n'))
        for side in ('good', 'bad'):
            self.write(f'{side}/a.txt', 'same\n')
        link = os.path.join(self.dir, 'bad', 'data')
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', link, os.path.dirname(outside)], capture_output=True, check=True)
            self.addCleanup(os.rmdir, link)
        else:
            os.symlink(os.path.dirname(outside), link)
            os.symlink(os.path.join(self.dir, 'nowhere'), os.path.join(self.dir, 'good', 'gone'))
            os.mkfifo(os.path.join(self.dir, 'good', 'pipe'))
        check = 'import os, sys\nsys.exit(os.path.exists("data/x.txt"))\n'
        code, out = whittle('diff', 'good', 'bad', '--', PY, '-c', check, cwd=self.dir)
        self.assertIn('BAD passes in all 3 runs', out)
        self.assertIn('BAD: 1 not copied, as whittle copies files only', out)
        self.assertIn('): data', out)
        if os.name != 'nt':
            self.assertIn('GOOD: 2 not copied, as whittle copies files only', out)
            self.assertIn('): gone, pipe', out)

    def test_an_empty_revision_is_an_empty_tree(self):
        # held-out attack: git writes only a header for an empty tree, and tarfile's error came out as a traceback
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(repo)

        def git(*args):
            subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *args], check=True,
                           capture_output=True)
        git('init', '-q')
        git('commit', '-q', '--allow-empty', '-m', 'nothing yet')
        self.write('repo/app.py', 'raise RuntimeError("boom")\n')
        git('add', '.')
        git('commit', '-q', '-m', 'app')
        code, out = whittle('diff', 'HEAD~1', 'HEAD', '--', PY, 'app.py', cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn('app.py: added', out)
        self.assertCleanExit(out)

    def test_a_file_against_a_tree_is_refused(self):
        # held-out attack: in a repository with a file named `main`, `diff main~1 main` read BAD as that file and ran
        # the command in the user's own folder (as a diff of two files does); a folder against a file did the same
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(repo)

        def git(*args):
            subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *args], check=True,
                           capture_output=True)
        git('init', '-q', '-b', 'main')
        for text in ('ok\n', 'ok\nBAD\n'):
            self.write('repo/ok.txt', text)
            git('add', '.')
            git('commit', '-q', '-m', 'step')
        touch = "open('TOUCHED', 'w').close(); assert 'BAD' not in open('ok.txt').read()"
        code, out = whittle('diff', '-j', '1', 'HEAD~1', '.', '--', PY, '-c', touch, cwd=repo)  # a folder and a
        self.assertEqual(code, 0, out)                                                       # revision: two trees
        self.assertIn('ok.txt:2\n    + BAD', out)
        self.write('repo/main', 'a file named like the branch\n')
        code, out = whittle('diff', 'main~1', 'main', '--', PY, '-c', touch, cwd=repo)
        self.assertEqual(code, 4, out)
        self.assertIn('whittle: main is a file here and also a git revision', out)
        os.remove(os.path.join(repo, 'main'))
        self.write('repo/main/a.txt', 'a folder named like the branch\n')
        code, out = whittle('diff', 'main~1', 'main', '--', PY, '-c', touch, cwd=repo)
        self.assertEqual(code, 4, out)
        self.assertIn('whittle: main is a folder here and also a git revision', out)
        folder, file = os.path.dirname(self.write('gdir/ok.txt', 'ok\n')), self.write('bfile.txt', 'ok\nBAD\n')
        for good, bad, said in ((folder, file, 'GOOD is a folder and BAD is a file'),
                                (file, folder, 'GOOD is a file and BAD is a folder')):
            code, out = whittle('diff', good, bad, '--', PY, '-c', touch, cwd=self.dir)
            self.assertEqual(code, 4, out)
            self.assertIn(f'whittle: {said}; diff compares two files, or two trees (folders or git revisions)', out)
        self.assertFalse(os.path.exists(os.path.join(repo, 'TOUCHED')) or os.path.exists(os.path.join(self.dir, 'TOUCHED')))
        self.assertCleanExit(out)

    def test_a_run_that_swaps_a_file_and_a_folder_gets_goods_tree_back(self):
        # held-out attack: a run that turned keep.txt into a folder, the folder sub/ into a file, or made a folder where
        # BAD adds a file, stopped whittle with "Permission denied" or "Cannot create a file when that file already
        # exists"; and a run that turned sub/ into a link to a folder outside had whittle write sub/x.txt through it
        outside = os.path.join(self.dir, 'outside')
        self.write('outside/precious.txt', 'mine\n')  # whittle removes what a run made, but never through a link
        for side, app in (('good', 'ok\n'), ('bad', 'ok\nBAD\n')):
            self.write(f'{side}/app.txt', app)
            self.write(f'{side}/keep.txt', 'keep\n')
            self.write(f'{side}/sub/x.txt', 'x\n')
        self.write('bad/added.txt', 'new\n')
        link = ("def link(to, name):\n    subprocess.run(['cmd', '/c', 'mklink', '/J', name, to], check=True, "
                "capture_output=True)\n" if os.name == 'nt' else 'def link(to, name):\n    os.symlink(to, name)\n')
        script = self.write('swap.py', (
            'import os, shutil, subprocess, sys\n' + link +
            "sys.argv[1] == 'outside' or os.path.lexists('loop') or link(os.getcwd(), 'loop')  # a link back up\n"
            "assert open('keep.txt').read() == 'keep\\n' and open('sub/x.txt').read() == 'x\\n'\n"
            "bad = 'BAD' in open('app.txt').read()\n"
            "os.remove('keep.txt'); os.makedirs('keep.txt/inside')\n"
            "try:\n    shutil.rmtree('sub')\n"
            "except OSError:  # whittle left the link there\n    os.unlink('sub') if os.path.islink('sub') else os.rmdir('sub')\n"
            f"if sys.argv[1] == 'file': open('sub', 'w').write('now a file')\n"
            f"else: link({outside!r}, 'sub')\n"
            "os.path.exists('added.txt') or os.makedirs('added.txt/d')\n"
            "if bad: raise ValueError('bad')\n"))
        for how in ('file', 'link', 'outside'):  # outside: sub/ a link out and nothing else, so it is the next stage's
            code, out = whittle('diff', '-j', '1', os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad'), '--',
                                PY, script, how)
            self.assertEqual(code, 0, out)
            self.assertIn('app.txt:2\n    + BAD', out)
            self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)
            self.assertEqual(os.listdir(outside), ['precious.txt'], 'whittle wrote or deleted through a link a run made')
        self.assertCleanExit(out)

    def test_a_revision_git_cannot_read_says_why(self):
        code, out = whittle('diff', 'v0.1', 'v0.2', '--', PY, '-c', 'pass', cwd=self.dir)  # not a repository
        self.assertEqual(code, 4, out)
        self.assertIn('v0.1 is not a file, a directory or a git revision of the repository here\ngit says: ', out)
        self.assertCleanExit(out)

    def test_an_env_dump_that_is_a_folder_is_one_sentence(self):
        os.mkdir(os.path.join(self.dir, 'adir'))
        code, out = whittle('diff', '--env', os.path.join(self.dir, 'adir'), self.write('bad.env', 'A=1\n'), '--', PY,
                            '-c', 'pass')
        self.assertEqual(code, 4, out)
        self.assertIn('adir is a folder; diff --env compares two environment dumps', out)

    def test_an_env_dump_with_no_variables_is_one_sentence(self):
        # held-out attack: PowerShell's `set > good.env` writes an empty file (set is Set-Variable there), and whittle
        # took it as an environment with nothing in it
        for empty in ('', '# only a comment\n\n', 'Name  Value\n----  -----\n'):
            code, out = whittle('diff', '--env', self.write('good.env', empty), self.write('bad.env', 'A=1\n'), '--',
                                PY, '-c', 'pass')
            self.assertEqual(code, 4, out)
            self.assertIn('good.env holds no KEY=VALUE lines, so it is no environment dump', out)
            self.assertCleanExit(out)

    def test_diff_two_files_finds_the_one_line(self):
        good, bad = self.write('good.toml', self.config(7)), self.write('bad.toml', self.config(-7, key20=200))
        code, out = whittle('diff', good, bad, '--', PY, fixture('config.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('bad.toml:8\n    - key7 = 7\n    + key7 = -7', out)
        self.assertIn('BAD - these fails that way 0/3\nso reverting just these ends this failure', out)

    def test_good_that_fails_alike_only_by_its_summary_is_told_apart(self):
        # GOOD lacks the 46-character key alpha_k..., BAD has it but lacks beta_k...: both read `KeyError: <str>`, so
        # e3c1732 refused ("GOOD fails the same way too"); their whole errors differ, and those are compared instead
        alpha = 'alpha_' + 'k' * 40
        good, bad = self.write('good.txt', 'n=1\nm=1\n'), self.write('bad.txt', f'n=2\nm=1\n{alpha}=1\n')
        code, out = whittle('diff', good, bad, '--', PY, fixture('keys.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('GOOD fails as the target by its fingerprint, but with another whole error', out)
        self.assertIn(f'1 of 2 changes cause it', out)
        self.assertIn(f'    + {alpha}=1\nverified: GOOD + these fails as the target 3/3', out)

    def test_a_diff_answer_failing_on_another_key_of_the_code_is_searched_again(self):
        # BAD drops both dict entries and fails on alpha_k...; GOOD minus beta's entry fails on beta_k...: both values
        # are in the code, so both read <in>, and that answer was verified (and BAD minus it "fails that way" too)
        alpha, beta = 'alpha_' + 'k' * 40, 'beta_' + 'k' * 40
        lookups = f"for k in ({alpha!r}, {beta!r}):\n    if k not in d:\n        raise ValueError(f'bad entry {{k!r}}')\n"
        good = self.write('good/app.py', f"d = {{\n    {beta!r}: 2,\n    {alpha!r}: 1,\n}}\n" + lookups)
        bad = self.write('bad/app.py', 'd = {\n}\n' + lookups)
        # --in-place: copied alone, a traceback line may name the run folder, which reads as another line
        code, out = whittle('diff', good, bad, '--in-place', '--', PY, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('fail as the target by its fingerprint, but with another whole error', out)
        self.assertIn(f"1 of 2 changes cause it", out)
        self.assertIn(f"    -     {alpha!r}: 1,\nverified: GOOD + these fails as the target 3/3; BAD - these fails that way "
                      '0/3\nso reverting just these ends this failure', out)

    def test_a_diff_search_again_runs_no_candidate_the_first_search_ran(self):
        # the same as shrink's: the second search of a diff takes the outcome of a candidate the first one ran from the
        # first's run, and runs only the others. diff --env, where a candidate is the set of variables chosen (two
        # files: the test after this one). BAD fails on T_A2's value; GOOD + T_A1's fails on another
        # one: searched again. 20 runs with each candidate run once, 23 when the second search runs them again
        alpha, beta = 'alpha_' + 'k' * 40, 'beta_' + 'k' * 40
        prog = self.write('prog.py', 'import os\n'
                          'for k in ("T_A2", "T_A1"):\n'
                          '    if os.environ.get(k, "ok") != "ok":\n'
                          '        raise ValueError(f"bad value {os.environ[k]!r}")\n')
        fill = ''.join(f'T_F{i}=%d\n' for i in range(8))  # eight changes that matter to nothing: the rounds try many sets
        good = self.write('good.env', 'T_A1=ok\nT_A2=ok\n' + fill % ((0,) * 8))
        bad = self.write('bad.env', f'T_A1={beta}\nT_A2={alpha}\n' + fill % ((1,) * 8))
        code, out = whittle('diff', good, bad, '--env', '-j', '1', '--', PY, prog)
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle searches again from the start, comparing whole errors', out)
        self.assertIn('1 of 10 changes cause it', out)
        self.assertLessEqual(int(re.search(r'\((\d+) runs\)', out)[1]), 21, out)

    def test_a_file_diff_search_again_runs_no_candidate_the_first_search_ran(self):
        # the same for two files: the by-hunk round refined every edit a second time, so no
        # candidate from round 2 on was known again by diff's memory and the second search ran them all again. Ten
        # one-line changes, each between kept lines; the answer is A2's. 25 runs here, 28 when they run again
        alpha, beta = 'alpha_' + 'k' * 40, 'beta_' + 'k' * 40

        def prog(a1, a2, f):
            lines = [f'A1 = {a1!r}\n', '# keep\n', f'A2 = {a2!r}\n', '# keep\n']
            for i in range(8):
                lines += [f'F{i} = {f}\n', '# keep\n']
            return ''.join(lines) + 'for v in (A2, A1):\n    if v != "ok":\n        raise ValueError(f"bad value {v!r}")\n'
        good, bad = self.write('g.py', prog('ok', 'ok', 0)), self.write('b.py', prog(beta, alpha, 1))
        # --in-place: copied alone, a traceback line may name the run folder, which reads as another line
        # --timeout 60: no run is near it, and with one given a run that a loaded machine slows past the timeout whittle
        # would set (3x the slowest first run + 1 s) is not run again: that extra run made 26 of the 25 counted below
        code, out = whittle('diff', good, bad, '-j', '1', '--in-place', '--timeout', '60', '--', PY,
                            '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle searches again from the start, comparing whole errors', out)
        self.assertIn('1 of 10 changes cause it', out)
        self.assertIn(f"+ A2 = '{alpha}'", out)
        self.assertLessEqual(int(re.search(r'\((\d+) runs\)', out)[1]), 25, out)

    def test_a_second_search_that_would_run_out_of_runs_is_not_begun(self):
        # --max-runs 19 pays for the first search and its check, not for a second search: the first answer, which fails
        # with another whole error, is reported NOT verified as it is. (With 30 runs the second search is made.)
        alpha, beta = 'alpha_' + 'k' * 40, 'beta_' + 'k' * 40
        prog = self.write('prog.py', 'import os\n'
                          'for k in ("T_A2", "T_A1"):\n'
                          '    if os.environ.get(k, "ok") != "ok":\n'
                          '        raise ValueError(f"bad value {os.environ[k]!r}")\n')
        fill = ''.join(f'T_F{i}=%d\n' for i in range(8))
        good = self.write('good.env', 'T_A1=ok\nT_A2=ok\n' + fill % ((0,) * 8))
        bad = self.write('bad.env', f'T_A1={beta}\nT_A2={alpha}\n' + fill % ((1,) * 8))
        code, out = whittle('diff', good, bad, '--env', '-j', '1', '--max-runs', '19', '--', PY, prog)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: GOOD + these fails as the target 0/3', out)
        self.assertIn('it fails as the target by its fingerprint, but with another whole error', out)
        self.assertNotIn('searches again', out)
        self.assertNotIn('stopped early', out)
        code, out = whittle('diff', good, bad, '--env', '-j', '1', '--max-runs', '30', '--', PY, prog)
        self.assertEqual(code, 0, out)
        self.assertIn('searches again', out)

    def test_diff_drops_a_whole_added_if_block(self):
        # pytest #15412 in small: an added function body with two checks; only the second one fails. Line by line,
        # `if not isinstance(...)`, `raise TypeError(` and `)` each look needed (any one alone breaks the code);
        # the block rounds remove the whole first `if` at once.
        good = self.write('good.py', 'def check(x, limit=None):\n    return x\n\n\nprint(check(5, 3))\n')
        body = ('    if limit is not None:\n        if not isinstance(limit, int):\n            raise TypeError(\n'
                '                "limit must be an int"\n            )\n        if x > limit:\n'
                '            raise ValueError(\n                f"{x} is over the limit"\n            )\n')
        bad = self.write('bad.py', 'def check(x, limit=None):\n' + body + '    return x\n\n\nprint(check(5, 3))\n')
        # --in-place: copied alone, a traceback line may name the run folder, which reads as another line
        code, out = whittle('diff', good, bad, '--in-place', '--', PY, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: ValueError: N is over the limit in check', out)
        self.assertIn('4 of 9 changes cause it', out)
        self.assertNotIn('TypeError', out)
        self.assertEqual(out.count('bad.py:'), 1, out)  # one hunk: the lines go in at one place

    def test_a_run_that_changes_its_tree_does_not_leak_into_the_next(self):
        # The program consumes its input file and rewrites its config at the same size, as a job might. With -j 1
        # every run shares one folder; each file a run changed must be written again before the next run, or the
        # next run finds no inbox.txt, or reads mode=fast in GOOD's config (only the modification time shows that).
        run = ('import os\nconf = open("app.conf").read()\nos.remove("inbox.txt")\n'
               'open("app.conf", "w").write(conf.replace("slow", "fast"))\n'
               'if "mode=fast" in conf:\n    raise ValueError("fast mode is broken")\n')
        for side, conf in (('good', 'mode=slow\nlevel=1\nname=a\n'), ('bad', 'mode=fast\nlevel=2\nname=b\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/inbox.txt', 'mail\n')
            self.write(f'{side}/app.conf', conf)
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 3 changes cause it', out)
        self.assertIn('+ mode=fast', out)

    def test_a_rewrite_that_keeps_the_old_time_is_seen_by_its_size(self):
        # Some file systems stamp times from a clock too coarse to tell whittle's write from a fast program's
        # rewrite right after it; here the program puts the old time back itself. The size still shows the change.
        run = ('import os\nbefore = os.stat("app.conf")\nconf = open("app.conf").read()\n'
               'open("app.conf", "w").write(conf.replace("slow", "fast and then some"))\n'
               'os.utime("app.conf", ns=(before.st_atime_ns, before.st_mtime_ns))\n'
               'if "mode=fast" in conf:\n    raise ValueError("fast mode is broken")\n')
        for side, conf in (('good', 'mode=slow\nlevel=1\n'), ('bad', 'mode=fast\nlevel=2\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/app.conf', conf)
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('+ mode=fast', out)

    @unittest.skipIf(os.name == 'nt' and not os.environ.get('WHITTLE_TEST_CTIME'),
                     'Windows keeps no change time that a program cannot set back (README, Limits)')
    def test_a_same_size_rewrite_that_keeps_the_old_time_is_seen_by_its_change_time(self):
        # held-out attack: the same size and the old modification time put back; Linux and macOS still move st_ctime
        run = ('import os\nbefore = os.stat("app.conf")\nconf = open("app.conf", "rb").read()\n'
               'open("app.conf", "wb").write(conf.replace(b"slow", b"fast"))  # bytes: the same size on Windows too\n'
               'os.utime("app.conf", ns=(before.st_atime_ns, before.st_mtime_ns))\n'
               'if b"mode=fast" in conf:\n    raise ValueError("fast mode is broken")\n')
        for side, conf in (('good', 'mode=slow\nlevel=1\n'), ('bad', 'mode=fast\nlevel=2\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/app.conf', conf)
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('+ mode=fast', out)

    def test_a_run_that_makes_a_file_read_only_does_not_stop_the_search(self):
        # the next candidate writes another app.conf; Windows will not delete a read-only file as it is
        run = ('import os, stat\nconf = open("app.conf").read()\nos.chmod("app.conf", stat.S_IREAD)\n'
               'if "mode=fast" in conf:\n    raise ValueError("fast mode is broken")\n')
        for side, conf in (('good', 'mode=slow\nlevel=1\n'), ('bad', 'mode=fast\nlevel=2\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/app.conf', conf)
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)

    def test_a_run_that_makes_a_file_read_only_gets_a_writable_copy_back(self):
        # on Windows os.chmod(f, S_IREAD) changes st_mode without changing mtime, size or ctime; without st_mode in
        # file_stamps(), the next run opened the read-only state.dat for writing and failed with PermissionError
        run = ('import os, stat\ncfg = open("settings.ini").read()\n'
               'with open("state.dat", "r+b") as f:\n    f.read()\n'
               'if "readonly_lock=1" in cfg:\n    os.chmod("state.dat", stat.S_IREAD)\n'
               '    raise RuntimeError("readonly_lock broke job")\n')
        for side, cfg in (('good', 'readonly_lock=0\nother=1\n'), ('bad', 'readonly_lock=1\nother=2\n')):
            self.write(f'{side}/run_job.py', run)
            self.write(f'{side}/state.dat', 'initial\n')
            self.write(f'{side}/settings.ini', cfg)
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run_job.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('+ readonly_lock=1', out)

    def temp_env(self):
        """An environment whose temp folder is a new empty one here, to see what whittle leaves in it."""
        temp = os.path.join(self.dir, 'temp')
        os.makedirs(temp, exist_ok=True)
        return temp, dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp)

    def test_what_a_run_creates_in_its_folder_is_gone_before_the_next(self):
        # a run appended to a new out.log and, on BAD, made it read-only; the next run could not
        # append (PermissionError), and BAD "ends in more than one way". The class: anything a run makes in its folder
        # (files, folders, read-only marks) must not reach the next run, which sees its candidate's files only
        k9 = ('import os, stat\ncfg = open("job.cfg").read()\nwith open("out.log", "a") as f:\n    f.write("run\\n")\n'
              'if "freeze=yes" in cfg:\n    os.chmod("out.log", stat.S_IREAD)\n    raise RuntimeError("frozen output")\n')
        made = ('import os, stat\nseen = sorted(os.listdir("."))\nif seen != ["job.cfg", "run.py"]:\n'
                '    raise RuntimeError("left by an earlier run: " + " ".join(seen))\n'
                'os.makedirs("cache/deep")\nopen("cache/deep/x.bin", "w").write("x")\nos.chmod("cache/deep/x.bin", stat.S_IREAD)\n'
                'open("lock", "w").close()\nos.chmod("lock", stat.S_IREAD)\n'
                'if "freeze=yes" in open("job.cfg").read():\n    raise RuntimeError("frozen output")\n')
        for name, run in (('k9', k9), ('made', made)):
            for side, cfg in (('good', 'freeze=no\nname=a\n'), ('bad', 'freeze=yes\nname=b\n')):
                self.write(f'{name}/{side}/run.py', run)
                self.write(f'{name}/{side}/job.cfg', cfg)
            for jobs in ('1', '2'):
                temp, env = self.temp_env()
                code, out = whittle('diff', 'good', 'bad', '-j', jobs, '--', PY, 'run.py', cwd=os.path.join(self.dir, name), env=env)
                self.assertEqual(code, 0, out)
                self.assertIn('1 of 2 changes cause it', out)
                self.assertIn('+ freeze=yes', out)
                self.assertEqual(os.listdir(temp), [], out)

    def test_what_a_run_creates_beside_a_shrink_input_is_gone_before_the_next(self):
        # the same in shrink: a run that leaves a backup beside its input made the next run see
        # it. The runs of the original and of the saved answer are in the user's own folder now,
        # which is never reset between runs (the user's own runs see what earlier ones left), so
        # the script writes its leftovers only beside copies, in whittle's run folders, which are
        script = self.write('bak.py', 'import os, sys\nfolder = os.path.dirname(sys.argv[1])\n'
                                      'if [n for n in os.listdir(folder)\n'
                                      '        if n.endswith(".bak") or n == "made"]:\n'
                                      '    raise RuntimeError("a backup is left")\n'
                                      'if os.path.abspath(folder) != os.path.abspath(sys.argv[2]):\n'
                                      '    open(sys.argv[1] + ".bak", "w").close()\n'
                                      '    os.makedirs(os.path.join(folder, "made"))\n'
                                      'if "BAD" in open(sys.argv[1]).read():\n    raise ValueError("bad")\n')
        path = self.write('in.txt', 'a\nb\nBAD\nc\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}', self.dir)
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'BAD')
        # what a run makes in the user's folder goes before the next run and when whittle ends
        self.assertEqual(sorted(os.listdir(self.dir)), ['bak.py', 'in.txt', 'in.whittled.txt'], out)

    @unittest.skipIf(os.name == 'nt', 'Windows does not keep a program out of a read-only folder')
    def test_a_run_that_makes_a_folder_read_only_gets_goods_tree_back(self):
        # a run that wrote sub/f.txt and then made sub read-only (chmod 555): whittle could not delete the
        # file, made it write-only (chmod 0200) and wrote GOOD's bytes into it; every later run saw an unreadable
        # file, and the work folder stayed behind in the temp folder
        run = ('import os\nif open("sub/f.txt").read() != "one" or not os.access("ro", os.W_OK):\n'
               '    raise AssertionError("an earlier run leaked")\n'
               'open("sub/f.txt", "w").write("changed")\nos.chmod("sub", 0o555)\nos.chmod("ro", 0o555)\n'
               'os.makedirs("gone")\nos.chmod("gone", 0)\n'
               'if "BOOM" in open("pad.txt").read():\n    raise ValueError("bad token BOOM")\n')
        for side, pad in (('good', 'pad\n'), ('bad', 'BOOM here\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/sub/f.txt', 'one')
            self.write(f'{side}/ro/keep.txt', 'keep')  # its folder made read-only, nothing in it changed
            self.write(f'{side}/pad.txt', pad)
        temp, env = self.temp_env()
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'run.py', cwd=self.dir, env=env)
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: ValueError: bad token BOOM in <module>  (BAD fails this way 3/3; GOOD: pass)', out)
        self.assertIn('+ BOOM here', out)
        self.assertEqual(os.listdir(temp), [], out)

    @unittest.skipIf(os.name == 'nt', 'a folder its owner cannot list (chmod 000) is a Linux and macOS thing')
    def test_a_run_that_locks_its_own_folder_gets_a_new_one(self):
        # a run that leaves its work folder unreadable (chmod 000 on itself): whittle cannot look into it, so the
        # thread takes a new folder (the old one goes at the end) and the search goes on
        run = ('import os\nconf = open("app.conf").read()\nos.chmod(".", 0)\n'
               'if "mode=fast" in conf:\n    raise ValueError("fast mode is broken")\n')
        for side, conf in (('good', 'mode=slow\nlevel=1\n'), ('bad', 'mode=fast\nlevel=2\n')):
            self.write(f'{side}/run.py', run)
            self.write(f'{side}/app.conf', conf)
        temp, env = self.temp_env()
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, os.path.join(self.dir, 'good', 'run.py'),
                            cwd=self.dir, env=env)
        self.assertEqual(code, 0, out)
        self.assertIn('+ mode=fast', out)
        self.assertEqual(os.listdir(temp), [], out)

    def test_max_runs_in_diff_stops_after_trust_runs_and_skips_second_search(self):
        # the search never passes --max-runs at any -j: it stops where the check of its answer still fits, and a
        # second search never starts when its runs would not fit either
        good = self.write('g.toml', ''.join(f'k{i} = {i}\n' for i in range(12)))
        bad = self.write('b.toml', ''.join(f'k{i} = {-7 if i == 7 else (0 if i == 0 else i * 10)}\n' for i in range(12)))
        runs = tempfile.mkdtemp(dir=self.dir)
        script = self.write('cnt.py', 'import os, sys, uuid\nopen(os.path.join(sys.argv[2], uuid.uuid4().hex), "w").close()\n'
                                      'd = dict(l.split(" = ", 1) for l in open(sys.argv[1]).read().splitlines() if " = " in l)\n'
                                      'assert int(d.get("k7", 0)) >= 0, "k7 negative"\n')
        code, out = whittle('diff', good, bad, '--max-runs', '17', '-j', '4', '--', PY, script, '{}', runs)
        self.assertEqual(code, 0, out)
        self.assertIn('stopped early', out)
        self.assertEqual(int(re.search(r'\((\d+) runs\):', out)[1]), 8, out)  # 17 less the check's 9
        self.assertLessEqual(len(os.listdir(runs)), 17, out)
        # second search skipped when its runs do not fit
        data = ''.join(f'n{i}={i}\n' for i in range(3)) + 'alpha_' + 'k' * 40 + '=1\n'
        code, out = whittle('shrink', self.write('k.txt', data), '--max-runs', '9', '-j', '1', '--', PY, fixture('keys.py'), '{}')
        self.assertNotIn('searches again from the start', out)
        self.assertCleanExit(out)

    def test_max_runs_counts_every_run_the_check_too(self):
        # the answer's check and a second search's runs of the original ran on top of --max-runs
        # (--max-runs 8 made 15 runs), and diff --env --max-runs 5 made 6 runs before its search began
        counted = ('import os, sys, uuid\nopen(os.path.join(sys.argv[-1], uuid.uuid4().hex), "w").close()\n'
                   'text = open(sys.argv[1]).read() if len(sys.argv) > 2 else ""\n')
        keys = self.write('keys.py', counted + 'd = dict(l.split("=", 1) for l in text.split() if "=" in l)\n'
                                               f"d['alpha_{'k' * 40}']\nd['beta_{'k' * 40}']\n")
        plain = self.write('plain.py', counted + 'if "BOOM" in text: raise ValueError("boom")\n')
        env = self.write('env.py', counted + 'if os.environ.get("V7") == "1": raise ValueError("v7 bad")\n')
        cases = [(['shrink', self.write('keys.txt', f'n0=0\nn1=1\nalpha_{"k" * 40}=1\n'), '--max-runs', '8', '-j', '8',
                   '--', PY, keys, '{}'], 8),
                 (['shrink', self.write('normal.txt', ''.join(f'line_{i}\n' for i in range(40)) + 'BOOM\n'),
                   '--max-runs', '15', '-j', '8', '--', PY, plain, '{}'], 15),
                 (['diff', '--env', self.write('g.env', ''.join(f'V{i}=0\n' for i in range(10))),
                   self.write('b.env', ''.join(f'V{i}=1\n' for i in range(10))), '--max-runs', '16', '-j', '4', '--', PY, env], 16)]
        for argv, cap in cases:
            runs = tempfile.mkdtemp(dir=self.dir)
            code, out = whittle(*argv, runs)
            self.assertCleanExit(out)
            self.assertIn(code, (0, 1), out)
            self.assertLessEqual(len(os.listdir(runs)), cap, out)
        for argv, least in ((['shrink', self.write('x.txt', 'BOOM'), '--max-runs', '5'], 6),
                            (['diff', '--env', self.dir + '/g.env', self.dir + '/b.env', '--max-runs', '5'], 15),
                            (['diff', '--env', self.dir + '/g.env', self.dir + '/b.env', '--max-runs', '9', '--runs', '2'], 10)):
            code, out = whittle(*argv, '--', PY, plain, '{}')
            self.assertEqual(code, 2, out)
            self.assertIn(f'--max-runs counts every run', out)
            self.assertIn(f'give at least {least}', out)

    def test_max_runs_holds_when_the_saved_answer_does_not_fail(self):
        # after a check of the saved answer that failed otherwise, the probe run and the check
        # under the original's name ran past --max-runs (a tool that takes no `.whittled.` name: javac, rustc)
        tool = self.write('tool.py', 'import os, sys, uuid\nopen(os.path.join(sys.argv[2], uuid.uuid4().hex), "w").close()\n'
                                     'if "whittled" in sys.argv[1]: sys.exit(0)\n'
                                     'if "BOOM" in open(sys.argv[1]).read(): raise ValueError("boom")\n')
        data = self.write('in.txt', ''.join(f'line_{i}\n' for i in range(20)) + 'BOOM\n')
        for cap in (12, 40):
            runs = tempfile.mkdtemp(dir=self.dir)
            code, out = whittle('shrink', data, '--max-runs', str(cap), '-j', '4', '--', PY, tool, '{}', runs)
            self.assertCleanExit(out)
            self.assertLessEqual(len(os.listdir(runs)), cap, out)
            # with room kept for it, the answer is still checked under its name
            self.assertIn('(kept original name)', out)

    def test_diff_trees_with_a_rename(self):
        util = ''.join(f'def f{i}(x):\n    return x + {i}\n\n' for i in range(6))
        self.write('good/pkg/util.py', util)
        self.write('good/pkg/__init__.py', '')
        self.write('good/main.py', 'from pkg.util import f3\nprint(f3(1))\n')
        self.write('good/README.txt', 'version 1\n')
        self.write('bad/pkg/helpers.py', util.replace('return x + 3', 'return x + 3 if x else None')
                   .replace('return x + 1', 'return x + 1  # one'))
        self.write('bad/pkg/__init__.py', '')
        self.write('bad/main.py', 'from pkg.helpers import f3\nprint(f3(0) + 1)\n')
        self.write('bad/README.txt', 'version 2\n')
        code, out = whittle('diff', 'good', 'bad', '--', PY, 'main.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'target: exit 1: TypeError: .+ in <module>')
        self.assertIn('pkg/helpers.py:11\n    -     return x + 3\n    +     return x + 3 if x else None', out)
        self.assertIn('    + print(f3(0) + 1)\n', out)  # the call that passes 0, shown in main.py's one hunk
        self.assertNotIn('README', out)
        self.assertNotIn('# one', out)
        self.assertIn('so reverting just these ends this failure', out)

    def test_a_file_that_becomes_a_folder_and_back(self):
        # GOOD's conf is a file and BAD's a folder, then the other way round. A candidate that keeps one and adds the
        # other cannot be written, so it counts as not failing; -j 1 makes every run reuse one folder.
        for name, good, bad in (('to-folder', 'conf', 'conf/main.ini'), ('to-file', 'conf/main.ini', 'conf')):
            with self.subTest(name):
                self.write(f'{name}/good/{good}', 'mode=old\n')
                self.write(f'{name}/bad/{bad}', 'mode=new\n')
                for side in ('good', 'bad'):
                    self.write(f'{name}/{side}/app.py',
                               f'import os\nif os.path.isfile({bad!r}):\n    raise ValueError("new layout")\n')
                code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'app.py', cwd=os.path.join(self.dir, name))
                self.assertEqual(code, 0, out)
                self.assertIn('2 of 2 changes cause it', out)
                self.assertIn(f'  {bad}: added\n', out)
                self.assertIn(f'  {good}: deleted\n', out)
                self.assertCleanExit(out)

    def test_names_that_differ_only_in_case(self):
        # GOOD's notes.txt, BAD's NOTES.txt, not alike enough to be a rename. Where names ignore case (Windows, macOS)
        # no tree can hold both, so the answer needs both changes; elsewhere the new file alone is enough.
        self.write('good/notes.txt', 'old\n')
        self.write('bad/NOTES.txt', 'new\n')
        for side in ('good', 'bad'):
            self.write(f'{side}/app.py', 'if open("NOTES.txt").read() == "new\\n":\n    raise ValueError("new notes")\n')
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'app.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 2 changes cause it' if ignores_case(self.dir) else '1 of 2 changes cause it', out)
        self.assertIn('  NOTES.txt: added\n', out)

    def test_a_folder_whose_files_all_go_is_gone_too(self):
        # git keeps no empty folders, so a candidate that deletes plugins/a.py has no plugins/ at all
        self.write('good/plugins/a.py', 'x = 1\n')
        for side, version in (('good', '1'), ('bad', '2')):
            self.write(f'{side}/version.txt', version)
            self.write(f'{side}/app.py', 'import os\nif not os.path.isdir("plugins"):\n    raise ValueError("no plugins")\n')
        code, out = whittle('diff', 'good', 'bad', '-j', '1', '--', PY, 'app.py', cwd=self.dir)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('  plugins/a.py: deleted\n', out)

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission bits only')
    def test_diff_folder_copies_keep_execute_permission_bits(self):
        # both folders hold an executable app.sh (755), BAD changes two lines and one fails; copies must keep +x
        body = '#!/bin/sh\nA={a}\nB={b}\nif [ "$B" = 2 ]; then echo "ValueError: bad" >&2; exit 1; fi\n'
        good_app = self.write('good/app.sh', body.format(a=1, b=1))
        bad_app = self.write('bad/app.sh', body.format(a=2, b=2))
        os.chmod(good_app, 0o755)
        os.chmod(bad_app, 0o755)
        check = self.write('check.sh', './app.sh\n')
        code, out = whittle('diff', os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad'),
                            '--', 'bash', check)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('    - B=1\n    + B=2\n', out)
        self.assertNotIn('A=2', out)
        self.assertIn('verified:', out)

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission bits only')
    def test_diff_folder_mode_only_difference_reports_permissions(self):
        # same bytes, 755 in GOOD and 644 in BAD: ./app.sh exits 126 when not executable; never blame GOOD
        good_app = self.write('good/app.sh', '#!/bin/sh\necho ok\n')
        bad_app = self.write('bad/app.sh', '#!/bin/sh\necho ok\n')
        os.chmod(good_app, 0o755)
        os.chmod(bad_app, 0o644)
        check = self.write('check.sh', './app.sh\n')
        code, out = whittle('diff', os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad'),
                            '--', 'bash', check)
        self.assertEqual(code, 0, out)
        self.assertIn('app.sh: 755 in GOOD, 644 in BAD', out)
        self.assertNotIn('not what causes it', out)
        self.assertNotIn('name a file outside it by its full path', out)
        # bash's own 'Permission denied' is read by exit code and last line: `verified (by exit code ...)`
        self.assertIn('fails as the target 3/3', out)
        self.assertNotIn('NOT verified', out)

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission bits only')
    def test_diff_run_that_chmods_copy_does_not_change_original(self):
        # a command that chmods app.sh in its copy must not alter GOOD or BAD, and the next run gets 755 back
        body = '#!/bin/sh\nA={a}\nB={b}\nif [ "$B" = 2 ]; then echo "ValueError: bad" >&2; exit 1; fi\n'
        good_app = self.write('good/app.sh', body.format(a=1, b=1))
        bad_app = self.write('bad/app.sh', body.format(a=2, b=2))
        os.chmod(good_app, 0o755)
        os.chmod(bad_app, 0o755)
        check = self.write('check.sh', './app.sh\nrc=$?\nchmod 600 app.sh\nexit $rc\n')
        code, out = whittle('diff', os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad'),
                            '-j', '1', '--', 'bash', check)
        self.assertEqual(code, 0, out)
        self.assertIn('    - B=1\n    + B=2\n', out)
        self.assertEqual(stat.S_IMODE(os.stat(good_app).st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(bad_app).st_mode), 0o755)

    def test_diff_environments_read_from_env_0(self):
        # `env -0` and /proc/<pid>/environ end each variable with a NUL byte, so a value can hold newlines
        good = self.write('good.env', b'LANG=C\0')
        bad = self.write('bad.env', b'LANG=C\0CERT=-----BEGIN-----\nAAAA\n-----END-----\0PS1=$ \0')
        app = 'import os\nif "\\n" in os.environ.get("CERT", ""):\n    raise ValueError("a multi-line cert")'
        code, out = whittle('diff', good, bad, '--env', '--', PY, '-c', app)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn("  CERT: (unset) -> '-----BEGIN-----\\nAAAA\\n-----END-----'\n", out)

    def test_a_value_of_an_env_0_dump_keeps_its_cr_lf(self):
        # CR LF became LF before the dump was split at its NULs, so a value `a\r\nBAD` lost its CR and
        # BAD passed in all 3 runs
        good = self.write('good.env', b'LANG=C\0PAY=a\r\nb\0')
        bad = self.write('bad.env', b'LANG=C\0PAY=a\r\nBAD\0')
        app = 'import os\nif "\\r\\nBAD" in os.environ.get("PAY", ""):\n    raise ValueError("crlf env")'
        code, out = whittle('diff', good, bad, '--env', '--', PY, '-c', app)
        self.assertEqual(code, 0, out)
        self.assertIn("  PAY: 'a\\r\\nb' -> 'a\\r\\nBAD'\n", out)

    def test_diff_environments(self):
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        common = 'LANG=C.UTF-8\nTERM=xterm-256color\nGIT_PAGER=cat\n'
        hook = common + ('GIT_INDEX_FILE=/nonexistent/outer/.git/index.lock\nGIT_AUTHOR_NAME=Ada\nGIT_EDITOR=:\n'
                         'GIT_AUTHOR_DATE=@1766080800 +0000\nGIT_PREFIX=\n')
        good, bad = self.write('terminal.env', common), self.write('hook.env', hook)
        code, out = whittle('diff', good, bad, '--env', '--', PY, fixture('git_commit.py'))
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 5 changes cause it', out)
        self.assertIn('GIT_INDEX_FILE: (unset) -> /nonexistent/outer/.git/index.lock', out)

    def test_diff_environments_ignores_whittles_own_environment(self):
        # Captured with `env > bad.env` in the broken shell, then run from it: FEATURE_A is set around whittle too.
        # GOOD leaves it unset, so on GOOD's side it must be unset, whatever whittle's own environment says.
        good, bad = self.write('good.env', 'LANG=C\n'), self.write('bad.env', 'LANG=C\nFEATURE_A=1\nFEATURE_B=1\n')
        app = 'import os\nif os.environ.get("FEATURE_A") == os.environ.get("FEATURE_B") == "1":\n    raise OSError("both")'
        code, out = whittle('diff', good, bad, '--env', '--', PY, '-c', app, env={**os.environ, 'FEATURE_A': '1'})
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 2 changes cause it', out)

    def test_diff_git_revisions(self):
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        git = lambda *args: subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid',
                                            *args], check=True, capture_output=True)
        os.makedirs(repo)
        git('init', '-q')
        lines = [f'LIMIT_{i} = {i}\n' for i in range(20)]
        self.write('repo/settings.py', ''.join(lines))
        self.write('repo/check.py', 'import settings\nassert settings.LIMIT_12 < 100, "limit too high"\n')
        git('add', '.')
        git('commit', '-q', '-m', 'v1')
        git('tag', 'v1')
        lines[3], lines[12], lines[17] = 'LIMIT_3 = 30\n', 'LIMIT_12 = 120\n', 'LIMIT_17 = 170\n'
        self.write('repo/settings.py', ''.join(lines))
        self.write('repo/NEWS.txt', 'v2: bigger limits\n')
        git('add', '.')
        git('commit', '-q', '-m', 'v2')
        code, out = whittle('diff', 'v1', 'HEAD', '--', PY, 'check.py', cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 4 changes cause it', out)
        self.assertIn('settings.py:13\n    - LIMIT_12 = 12\n    + LIMIT_12 = 120', out)
        self.assertEqual(subprocess.run(['git', '-C', repo, 'status', '--porcelain'], capture_output=True,
                                        text=True).stdout, '', 'whittle must never touch the checkout')

    def test_a_revision_skips_links_and_submodules(self):
        # a git tree can hold symlinks (mode 120000) and submodules (mode 160000, kind commit); revision() skips both
        # so neither is ever written into a run's folder
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(repo)

        def git(*args, **kw):
            return subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *args],
                                  check=True, capture_output=True, **kw)
        git('init', '-q')
        self.write('repo/v.txt', '1\n')
        self.write('repo/check.py',
                   'import os\n'
                   'assert not os.path.lexists("link") and not os.path.lexists("sub"), "skipped entry written"\n'
                   'if open("v.txt").read() == "2\\n":\n    raise ValueError("v changed")\n')
        git('add', '.')
        git('commit', '-q', '-m', 'base')
        base = git('rev-parse', 'HEAD').stdout.decode().strip()
        blob1 = git('hash-object', '-w', '--stdin', input=b'v.txt').stdout.decode().strip()
        git('update-index', '--add', '--cacheinfo', f'120000,{blob1},link')
        git('update-index', '--add', '--cacheinfo', f'160000,{base},sub')
        git('commit', '-q', '-m', 'v1')
        v1 = git('rev-parse', 'HEAD').stdout.decode().strip()
        self.write('repo/v.txt', '2\n')
        git('add', 'v.txt')
        blob2 = git('hash-object', '-w', '--stdin', input=b'other.txt').stdout.decode().strip()
        git('update-index', '--add', '--cacheinfo', f'120000,{blob2},link')
        git('update-index', '--add', '--cacheinfo', f'160000,{v1},sub')
        git('commit', '-q', '-m', 'v2')
        code, out = whittle('diff', 'HEAD~1', 'HEAD', '--', PY, 'check.py', cwd=repo)
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: ValueError: v changed', out)
        self.assertIn('1 of 1 changes cause it', out)
        self.assertIn('v.txt:1\n    - 1\n    + 2', out)
        self.assertNotIn('link', out.split('changes cause it')[1])  # never written, never a change
        self.assertIn('BAD: 2 not copied, as whittle copies files only', out)  # but said
        self.assertNotIn('sub', out.split('changes cause it')[1])


class CheckTest(CliTest):
    def test_check_lists_every_outcome(self):
        counter = self.state('count')
        code, out = whittle('check', '--runs', '6', '-j', '1', '--', PY, fixture('flaky.py'), counter)
        self.assertEqual(code, 1, out)
        lines = ["2x  exit 1: KeyError: 'session' in <module>", '2x  exit 1: TimeoutError: upstream slow in <module>', '2x  pass']
        self.assertEqual([out.find(line) for line in lines], sorted(out.find(line) for line in lines), out)  # ties: by name
        self.assertNotIn(-1, [out.find(line) for line in lines], out)

    def test_check_tells_three_causes_apart(self):
        # held-out tester 7: on Windows the chain line ended in \r\n and was missed, so these were one outcome, 6x
        code, out = whittle('check', '--runs', '6', '-j', '1', '--', PY, fixture('three_chains.py'),
                            os.path.join(self.dir, 'turn'))
        self.assertEqual(code, 1, out)
        for cause in (' (from ZeroDivisionError: division by zero)', " (from KeyError: 'k')", ''):
            self.assertRegex(out, rf'2x  exit 1: RuntimeError: x in <module> \(three_chains\.py:\d+\){re.escape(cause)}  \(')

    def test_check_tells_apart_errors_printed_over_one_generic_last_line(self):
        # held-out attacker set 5, H28: a batch file printed one of three ERR lines, then FAILED, exit 1; with no error
        # message read (a weak basis), check showed one outcome, '22x exit 1: FAILED', and said nothing of its basis
        counter = self.state('count')
        script = self.write('flaky_err.py', 'import sys\n'
                            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
                            'open(sys.argv[1], "w").write(str(n + 1))\n'
                            'said = [None, "ERR 0x1A bad header", "ERR 0x2B checksum mismatch",'
                            ' "ERR 0x3C truncated record"][n % 4]\n'
                            'if said is None:\n    print("all checks passed")\n    sys.exit(0)\n'
                            'print(said)\nprint("FAILED")\nsys.exit(1)\n')
        code, out = whittle('check', '--runs', '8', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 1, out)
        for said in ('ERR 0x1A bad header', 'ERR 0x2B checksum mismatch', 'ERR 0x3C truncated record'):
            self.assertRegex(out, rf'2x  exit 1: FAILED  \(also printed: {re.escape(said)}\)  \(', out)
        self.assertIn('2x  pass', out)
        self.assertIn('no error message was read (exit code and summary line only)', out)

    def test_check_splits_no_weak_failure_on_a_line_only_one_run_prints(self):
        # the known-bad for the split above: each run prints another line the masking keeps; no two runs share one, so
        # it tells nothing, and the runs are one way of ending
        counter = self.state('count')
        script = self.write('one_way.py', 'import sys\n'
                            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
                            'open(sys.argv[1], "w").write(str(n + 1))\n'
                            'print(["worker alpha started", "job bravo queued", "task charlie ran", "step delta began"]'
                            '[n % 4])\n'
                            'print("FAILED")\nsys.exit(1)\n')
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 0, out)
        self.assertIn('4x  exit 1: FAILED  (', out)
        self.assertNotIn('also printed', out)

    def cycling(self, name, lines):
        """A script that prints lines[n % len(lines)] (n counts its runs), then FAILED, and exits 1: a weak basis."""
        return self.write(name, 'import sys\n'
                          'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
                          'open(sys.argv[1], "w").write(str(n + 1))\n'
                          f'print({lines!r}[n % {len(lines)}])\nprint("FAILED")\nsys.exit(1)\n')

    def test_check_tells_apart_runs_by_a_word_that_changes(self):
        # review of 10517e4: reading lines that differ in one word as one line made two errors one way (`ENOSPC` /
        # `EACCES`), so a name that changes splits the runs too; each way shows the line, for the user to judge
        script = self.cycling('names.py', ['worker alpha started', 'worker bravo started', 'worker charlie started',
                                           'worker delta started'])
        code, out = whittle('check', '--runs', '8', '-j', '1', '--', PY, script, self.state('count'))
        self.assertEqual(code, 1, out)
        for name in ('alpha', 'bravo', 'charlie', 'delta'):
            self.assertIn(f'2x  exit 1: FAILED  (also printed: worker {name} started)  (', out)

    def test_check_tells_apart_two_error_codes_and_lines_printed_together(self):
        # review of 10517e4: two error codes, and two lines some runs print together where others print none, were
        # read as one way and the check said stable (exit 0)
        script = self.cycling('codes.py', ['write log: ENOSPC', 'write log: EACCES'])
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, script, self.state('codes'))
        self.assertEqual(code, 1, out)
        for said in ('write log: EACCES', 'write log: ENOSPC'):
            self.assertIn(f'2x  exit 1: FAILED  (also printed: {said})  (', out)
        script = self.cycling('stages.py', ['stage one done\nstage two done', ''])
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, script, self.state('stages'))
        self.assertEqual(code, 1, out)
        self.assertIn('2x  exit 1: FAILED  (also printed: stage one done / stage two done)  (', out)
        self.assertIn('2x  exit 1: FAILED  (none of the lines the others print)  (', out)

    def test_check_splits_no_weak_failure_on_a_set_printed_in_another_order(self):
        # review of 3af477f: a set of unquoted items prints in hash order, which changes from process to process
        script = self.cycling('sets.py', ['missing: {Color.RED, Color.BLUE}', 'missing: {Color.BLUE, Color.RED}'])
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, script, self.state('count'))
        self.assertEqual(code, 0, out)
        self.assertIn('4x  exit 1: FAILED  (', out)

    def test_check_tells_apart_errors_that_differ_in_one_word(self):
        # the known-bad for the two above: one changing word that says what went wrong still tells failures apart
        script = self.cycling('errs.py', ['upload failed: disk full', 'upload failed: quota full'])
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, script, self.state('count'))
        self.assertEqual(code, 1, out)
        for said in ('upload failed: disk full', 'upload failed: quota full'):
            self.assertIn(f'2x  exit 1: FAILED  (also printed: {said})  (', out)

    def test_check_of_a_stable_command(self):
        code, out = whittle('check', '--runs', '3', '--', PY, '-c', 'pass')
        self.assertEqual(code, 0, out)
        self.assertIn('3x  pass', out)

    def test_check_tells_apart_different_errors_ending_on_the_same_generic_line(self):
        # two alternating earlier errors followed by the same generic FATAL line must split into two outcomes
        counter = self.state('count')
        script = self.write(
            'job.py',
            'import sys\n'
            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
            'open(sys.argv[1], "w").write(str(n + 1))\n'
            'if n % 2 == 0:\n'
            '    print("ERROR: cache entry missing: session", file=sys.stderr)\n'
            'else:\n'
            '    print("ERROR: disk quota exceeded", file=sys.stderr)\n'
            'print("FATAL: worker aborted", file=sys.stderr)\n'
            'sys.exit(1)\n',
        )
        code, out = whittle('check', '--runs', '10', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r'5x  exit 1: FATAL: worker aborted  \(also printed: ERROR: cache entry missing: session\)  \(')
        self.assertRegex(out, r'5x  exit 1: FATAL: worker aborted  \(also printed: ERROR: disk quota exceeded\)  \(')

    def test_check_keeps_a_stable_error_with_varying_numbers_time_and_hex_id_as_one_outcome(self):
        # masking keeps numbers, times and hex ids from splitting a stable failure
        counter = self.state('count')
        script = self.write(
            'stable_ids.py',
            'import sys\n'
            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
            'open(sys.argv[1], "w").write(str(n + 1))\n'
            'hex_id = f"a{n + 1:07x}f"\n'
            'print(f"run {n + 1} at 12:00:{n:02d} id {hex_id}", file=sys.stderr)\n'
            'print(f"ERROR: attempt {n + 1} at 12:00:{n:02d} req 0x{hex_id} timed out", file=sys.stderr)\n'
            'print("FATAL: worker aborted", file=sys.stderr)\n'
            'sys.exit(1)\n',
        )
        code, out = whittle('check', '--runs', '6', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'6x  exit 1: FATAL: worker aborted  \(')
        self.assertNotIn('also printed', out)

    def test_check_keeps_a_stable_error_with_reordered_lines_as_one_outcome(self):
        # printing the same lines in a different order on different runs is still one outcome
        counter = self.state('count')
        script = self.write(
            'reordered.py',
            'import sys\n'
            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
            'open(sys.argv[1], "w").write(str(n + 1))\n'
            'lines = ["ERROR: cache entry missing: session", "ERROR: disk quota exceeded", "worker step done"]\n'
            'if n % 2:\n'
            '    lines.reverse()\n'
            'for line in lines:\n'
            '    print(line, file=sys.stderr)\n'
            'print("FATAL: worker aborted", file=sys.stderr)\n'
            'sys.exit(1)\n',
        )
        code, out = whittle('check', '--runs', '6', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'6x  exit 1: FATAL: worker aborted  \(')
        self.assertNotIn('also printed', out)

    def test_check_keeps_a_stable_error_with_a_repeating_random_word_above_it_as_one_outcome(self):
        # ordinary non-error words above a read error message (drawn from 10 words so several repeat 2+ times)
        # do not mean the failure changed
        counter = self.state('count')
        script = self.write(
            'rand_word.py',
            'import sys\n'
            'try:\n    n = int(open(sys.argv[1]).read())\nexcept OSError:\n    n = 0\n'
            'open(sys.argv[1], "w").write(str(n + 1))\n'
            'words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]\n'
            'pick = [0, 1, 2, 0, 3, 1, 4, 5, 2, 6, 7, 3, 8, 9][n % 14]\n'
            'print(words[pick], file=sys.stderr)\n'
            'print("FATAL: worker aborted", file=sys.stderr)\n'
            'sys.exit(1)\n',
        )
        code, out = whittle('check', '--runs', '14', '-j', '1', '--', PY, script, counter)
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'14x  exit 1: FATAL: worker aborted  \(')
        self.assertNotIn('also printed', out)


class HostileTest(CliTest):
    """Bad input must end in one clear sentence and a non-zero exit, never a traceback or a hang."""

    def test_a_relative_script_in_a_folder_diff_gets_a_hint(self):
        # the command runs inside each candidate folder, so a script named relative to where whittle started is lost
        for side, text in (('good', 'ok'), ('bad', 'BOOM')):
            self.write(f'{side}/a.txt', text)
        self.write('check.py', 'import sys\nsys.exit("BOOM" in open("a.txt").read())\n')
        code, out = whittle('diff', 'good', 'bad', '--', PY, 'check.py', cwd=self.dir)
        self.assertEqual(code, 3)
        self.assertIn('name a file outside it by its full path', out)
        self.assertCleanExit(out)
        code, out = whittle('diff', 'good', 'bad', '--', PY, os.path.join(self.dir, 'check.py'), cwd=self.dir)
        self.assertEqual(code, 0, out)

    def test_command_not_found(self):
        code, out = whittle('check', '--', 'no-such-command-xyz')
        self.assertEqual(code, 4)
        self.assertIn('no-such-command-xyz', out)
        self.assertCleanExit(out)

    def test_a_revision_with_no_git_installed_is_one_sentence(self):
        env = dict(os.environ, PATH=os.path.join(self.dir, 'nothing-here'))  # no git to be found
        code, out = whittle('diff', 'v1.0', 'v1.1', '--', PY, '-c', 'pass', cwd=self.dir, env=env)
        self.assertEqual(code, 4)
        self.assertIn('v1.0 is not a file or a directory, and git is not installed', out)
        self.assertCleanExit(out)

    def test_a_timeout_too_short_for_a_diff_says_to_raise_it(self):
        good, bad = self.write('good.txt', 'ok\n'), self.write('bad.txt', 'BOOM\n')
        # a command that cannot end in time: 'pass' could end in the moment between the timeout and the poll after it
        # on a busy machine (whittle then reads its exit code), and the test failed now and then under load
        code, out = whittle('diff', good, bad, '--timeout', '0.001', '--', PY, '-c', 'import time; time.sleep(5)')
        self.assertEqual(code, 3)
        self.assertIn('GOOD fails the same way too', out)
        self.assertIn('raise --timeout', out)

    def test_good_failing_only_during_the_search_is_called_flaky(self):
        # GOOD passes its three runs before the search, then fails as the target on the 8th run
        # (whether persistently or just once): the empty set, the search's first candidate, would be
        # the answer ("0 of 1 changes cause it") without this check. (The 8th: since 2026-12-19 BAD
        # runs once more, copied alone, before the search.)
        good, bad = self.write('good.txt', 'ok\n'), self.write('bad.txt', 'BOOM\n')
        for op in ('>=', '=='):
            counter = self.state(f'runs_{op == "=="}.txt', '0')
            script = self.write(f'flaky_good_{op == "=="}.py', 'import sys\nn = int(open(sys.argv[2]).read()) + 1\n'
                                'open(sys.argv[2], "w").write(str(n))\n'
                                f'if "BOOM" in open(sys.argv[1]).read() or n {op} 8:\n'
                                '    raise ValueError("boom")\n')
            code, out = whittle('diff', good, bad, '-j', '1', '--', PY, script, '{}', counter)
            self.assertEqual(code, 3, (op, out))
            self.assertIn('GOOD failed as the target during the search, after passing 3/3', out)
            self.assertNotIn('0 of', out)
            self.assertCleanExit(out)

    def test_good_failing_mid_search_after_being_cached_is_called_flaky(self):
        # GOOD passes until run 11 (after the last round already tested and cached () on run 9): without re-checking
        # GOOD, whittle blamed an innocent line and printed verified
        script = self.write('late_flake.py', 'import sys\nn = int(open(sys.argv[2]).read()) + 1\n'
                            'open(sys.argv[2], "w").write(str(n))\n'
                            'if "BOOM" in open(sys.argv[1]).read() or n >= 11:\n    raise ValueError("boom")\n')
        good = self.write('g.txt', 'a=1\nb=2\nc=3\nd=4\n')
        bad = self.write('b.txt', 'a=10\nb=20\nc=30\nBOOM\n')
        for extra in ([], ['--max-runs', '18']):
            counter = self.state(f'runs_{len(extra)}.txt', '0')
            code, out = whittle('diff', good, bad, '-j', '1', *extra, '--', PY, script, '{}', counter)
            self.assertEqual(code, 3, (extra, out))
            self.assertIn('GOOD failed as the target during the search', out)
            self.assertNotIn('\nverified:', out)
            self.assertCleanExit(out)
        # even when BAD - found passes (back == 0), GOOD failing mid-search must still be caught after search()
        script2 = self.write('late_flake2.py', 'import sys\nn = int(open(sys.argv[2]).read()) + 1\n'
                             'open(sys.argv[2], "w").write(str(n))\nd = open(sys.argv[1]).read()\n'
                             'if "BOOM" in d or (n >= 11 and "d=40" not in d): raise ValueError("boom")\n')
        bad2 = self.write('b2.txt', 'BOOM\nb=20\nc=30\nd=40\n')
        code, out = whittle('diff', good, bad2, '-j', '1', '--', PY, script2, '{}',
                            self.state('runs_b2.txt', '0'))
        self.assertEqual(code, 3, out)
        self.assertIn('GOOD failed as the target during the search', out)
        self.assertNotIn('\nverified:', out)

    def test_work_folders_go_even_when_a_run_leaves_read_only_files(self):
        # git makes its object files read-only, and rmtree will not delete those on Windows as they are
        temp = os.path.join(self.dir, 'temp')
        os.makedirs(temp)
        env = dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp)
        for side, text in (('good', 'ok'), ('bad', 'BOOM')):
            self.write(f'{side}/a.txt', text)
        check = ('import os, stat, sys\nif not os.path.exists("made.txt"):\n    open("made.txt", "w").write("x")\n'
                 '    os.chmod("made.txt", stat.S_IREAD)\nsys.exit("BOOM" in open("a.txt").read())\n')
        code, out = whittle('diff', 'good', 'bad', '--', PY, '-c', check, cwd=self.dir, env=env)
        self.assertEqual(code, 0, out)
        self.assertEqual([name for name in os.listdir(temp) if name.startswith('whittle-')], [])

    def test_input_that_does_not_fail(self):
        path = self.write('ok.json', price_list(items=3, bad_at=99))
        code, out = whittle('shrink', path, '--', PY, fixture('price.py'), '{}')
        self.assertEqual(code, 3)
        self.assertIn('passes in all 3 runs, so there is nothing to find', out)
        self.assertCleanExit(out)

    def test_empty_input(self):
        code, out = whittle('shrink', self.write('empty.txt', b''), '--', PY, fixture('contains.py'), '{}', 'x')
        self.assertEqual(code, 3)
        self.assertIn('passes in all 3 runs, so there is nothing to find', out)
        self.assertCleanExit(out)

    def test_a_20_mb_file_shrinks_to_its_one_bad_token(self):
        # 200,000 lines of 87 bytes; line 137,422 holds the culprit inside one long word
        lines = [b'x' * 86 + b'\n'] * 200000
        lines[137421] = b'line_137421_BOOM_' + lines[137421]
        path = self.write('big.txt', b''.join(lines))
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'big.whittled.txt')), b'BOOM')

    def test_a_revision_holding_two_names_that_differ_only_in_case(self):
        # git can hold README and readme side by side; a file system that ignores case cannot, so whittle refuses
        # there instead of writing one over the other. Elsewhere they are two files like any others.
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(repo)

        def git(*args, **kw):
            return subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *args],
                                  check=True, capture_output=True, **kw)
        git('init', '-q')
        self.write('repo/check.py', 'import sys\nsys.exit(open("v.txt").read() == "2\\n")\n')
        self.write('repo/v.txt', '1\n')
        git('add', '.')
        git('commit', '-q', '-m', 'v1')
        self.write('repo/v.txt', '2\n')
        git('add', 'v.txt')
        blob = git('hash-object', '-w', '--stdin', input=b'docs\n').stdout.decode().strip()
        for name in ('README', 'readme'):  # straight into the index, whatever the file system does with the names
            git('update-index', '--add', '--cacheinfo', f'100644,{blob},{name}')
        git('commit', '-q', '-m', 'v2')
        code, out = whittle('diff', 'HEAD~1', 'HEAD', '--', PY, 'check.py', cwd=repo)
        if ignores_case(self.dir):
            self.assertEqual(code, 4, out)
            self.assertIn('BAD holds README and readme', out)
        else:
            self.assertEqual(code, 0, out)
            self.assertIn('1 of 3 changes cause it', out)
        self.assertCleanExit(out)

    @unittest.skipUnless(os.name == 'nt', 'git refuses .GIT and GIT~1 on Windows only')
    def test_a_revision_holding_dot_git_or_short_name_is_refused_on_windows(self):
        # held-out attack: a revision holding .GIT/file.txt or GIT~1/file.txt was written into the run's folder, making
        # git commands there treat it as a repository; git for Windows refuses both (error: invalid path)
        if not shutil.which('git'):
            self.skipTest('git is not installed')
        repo = os.path.join(self.dir, 'repo')
        os.makedirs(repo)

        def git(*args, **kw):
            return subprocess.run(['git', '-C', repo, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *args],
                                  check=True, capture_output=True, **kw)
        git('init', '-q')
        self.write('repo/v.txt', '1\n')
        git('add', '.')
        git('commit', '-q', '-m', 'v1')
        git('tag', 'v1')
        blob = git('hash-object', '-w', '--stdin', input=b'x\n').stdout.decode().strip()
        marker = os.path.join(self.dir, 'ran.txt')
        for part in ('.GIT', 'GIT~1'):
            inner = git('mktree', input=f'100644 blob {blob}\tfile.txt\n'.encode()).stdout.decode().strip()
            root = git('mktree', input=f'040000 tree {inner}\t{part}\n'.encode()).stdout.decode().strip()
            bad = git('commit-tree', root, '-m', part).stdout.decode().strip()
            code, out = whittle('diff', 'v1', bad, '--', PY, '-c', f'open({marker!r}, "w").close()', cwd=repo)
            self.assertEqual(code, 4, out)
            self.assertIn(f'holds {part}/file.txt', out)
            self.assertIn('git refuses it on Windows', out)
            self.assertFalse(os.path.exists(marker), 'refused revision must not write or run anything')
            self.assertCleanExit(out)

    def test_a_failure_that_needs_no_input_says_so(self):
        path = self.write('x.txt', 'a\nb\nc\n')
        code, out = whittle('shrink', path, '--', PY, '-c', 'raise RuntimeError("always fails")', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('an empty input fails the same way', out)
        self.assertNotIn('--timeout', out)
        # with no `{}`, emptying the file on disk fails the same way too: it does not depend on it (an error that says
        # something: a silent exit compared by its code alone is not verified on an empty answer, test_weak_basis)
        code, out = whittle('shrink', path, '--', PY, '-c', 'raise RuntimeError("always fails")')
        self.assertEqual(code, 0, out)
        self.assertIn('an empty input fails the same way', out)
        # too short to start: a command that sleeps, so no run can end before its timeout on a busy machine (with
        # `pass`, a run that ended before whittle's timer thread woke read as a pass on loaded Linux: pass | timeout)
        # (a hang is a weak target: an empty input that hangs is said, but NOT verified, 279b3cf)
        code, out = whittle('shrink', path, '--timeout', '0.001', '--', PY, '-c', 'import time; time.sleep(5)')
        self.assertIn('but it is empty: every run hung', out)
        self.assertIn('raise --timeout', out)

    def test_braces_inside_code_are_named_when_the_input_does_not_matter(self):
        # `{}` is the input's place even inside a word, so `d={}` in a -c script becomes a path and a SyntaxError
        # that no input changes: the answer is empty, and whittle names the word it replaced in
        path = self.write('x.txt', 'a\nBAD\nb\n')
        code, out = whittle('shrink', path, '--', PY, '-c',
                            "import sys; d={}; assert 'BAD' not in open(sys.argv[1]).read()", '{}')
        self.assertIn('an empty input fails the same way', out)
        self.assertIn("replaced by the input's path too", out)
        self.assertIn('import sys; d={}', out)
        code, out = whittle('shrink', path, '--', PY, '-c', 'raise RuntimeError("always fails")', '{}')
        self.assertIn('an empty input fails the same way', out)
        self.assertNotIn("replaced by the input's path too", out)  # `{}` alone is the input's place: nothing to name

    def test_a_device_or_an_empty_name_is_one_sentence(self):
        # a device (CON or NUL on Windows, /dev/null elsewhere) would be read forever (CON hung): refused before a run
        for argv, said in ((['shrink', os.devnull], 'is not a regular file'), (['shrink', ''], 'the file name is empty'),
                           (['diff', '--env', os.devnull, self.write('b.env', 'A=1\n')], 'is not a regular file'),
                           (['diff', '', self.write('b.txt', 'x\n')], 'the file name is empty')):
            code, out = whittle(*argv, '--', PY, '-c', 'pass')
            self.assertEqual(code, 4, (argv, out))
            self.assertIn(said, out)
            self.assertCleanExit(out)

    @unittest.skipIf(os.name == 'nt', 'a named pipe is a Linux and macOS file (mkfifo)')
    def test_an_answer_path_that_is_a_pipe_stops_before_the_search(self):
        # in.whittled.txt a pipe no one reads: whittle hung at its first save, with no word
        path = self.write('in.txt', 'a\nb\nBOOM\n')
        os.mkfifo(os.path.join(self.dir, 'in.whittled.txt'))
        temp, env = os.path.join(self.dir, 'temp'), dict(os.environ, TMPDIR=os.path.join(self.dir, 'temp'))
        os.makedirs(temp)
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM', env=env, timeout=60)
        self.assertEqual(code, 4, out)  # a file problem, like a folder in the way (next test)
        self.assertIn('which is a folder or read-only, or a pipe or a device', out)
        self.assertNotIn('target:', out)

    def test_an_answer_path_in_the_way_stops_before_the_search(self):
        path = self.write('in.txt', 'a\nb\nBOOM\n')
        answer = os.path.join(self.dir, 'in.whittled.txt')
        os.mkdir(answer)  # a folder where the answer goes: said before any run, not after the whole search
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 4, out)
        self.assertIn('which is a folder or read-only', out)
        self.assertNotIn('target:', out)
        os.rmdir(answer)
        self.write('in.whittled.txt', 'old answer\n')
        os.chmod(answer, stat.S_IREAD)
        self.addCleanup(os.chmod, answer, stat.S_IWRITE | stat.S_IREAD)
        if os.access(answer, os.W_OK):
            self.skipTest('running as root: a read-only file is still writable')
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 4, out)
        self.assertIn('which is a folder or read-only', out)

    @unittest.skipUnless(os.name == 'nt', 'Hidden and System file attributes are Windows only')
    def test_a_hidden_or_system_answer_file_is_overwritten_on_windows(self):
        # held-out attack: attrib +H hid.whittled.txt made open(..., 'wb') fail with PermissionError after the search
        # ran, losing the answer; opening the existing file in place ('r+b') and truncating it overwrites both +H and +S
        for flags in (['+H'], ['+H', '+S']):
            path = self.write('hid.txt', 'a\nb\nBOOM\nc\n')
            answer = self.write('hid.whittled.txt', 'old contents longer than the answer\n')
            subprocess.run(['attrib', *flags, answer], check=True)
            self.addCleanup(lambda p=answer: os.path.exists(p) and subprocess.run(['attrib', '-H', '-S', p],
                                                                                  capture_output=True))
            code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
            subprocess.run(['attrib', '-H', '-S', answer], check=True)
            self.assertEqual(code, 0, out)
            self.assertIn('(replacing the file that was there)', out)
            self.assertEqual(read(answer), b'BOOM')
            self.assertCleanExit(out)

    def test_an_unwritable_answer_file_still_prints_the_answer(self):
        # held-out attack: when saving fails (a folder appears at the answer path mid-search, or another program holds
        # the file open on Windows), whittle never loses the answer: it prints it, says why it could not write, exit 4 (no file holds the answer).
        # The folder sits at the checkpoint's path too: a smaller failing case the search cannot keep never ends it.
        path = self.write('mid.txt', 'a\nb\nBOOM\nc\n')
        answer, unverified = (os.path.join(self.dir, f'mid.{word}.txt') for word in ('whittled', 'unverified'))
        script = self.write('block.py', 'import os, sys\n'
                                        f'os.makedirs({answer!r}, exist_ok=True)\n'
                                        f'os.makedirs({unverified!r}, exist_ok=True)\n'
                                        'if "BOOM" in open(sys.argv[1]).read(): sys.exit("ERROR_42")\n')
        code, out = whittle('shrink', path, '--', PY, script, '{}')
        self.assertEqual(code, 4, out)
        self.assertIn('---\nBOOM\n', out)
        self.assertIn(f'whittle: could not write {answer}: ', out)
        self.assertCleanExit(out)
        if os.name == 'nt':
            import ctypes
            locked_in = self.write('locked.txt', 'a\nb\nBOOM\nc\n')
            locked_out = self.write('locked.whittled.txt', 'old\n')
            handle = ctypes.windll.kernel32.CreateFileW(locked_out, 0x80000000, 0, None, 3, 0, None)
            self.assertNotEqual(handle, -1)
            try:
                code, out = whittle('shrink', locked_in, '--', PY, fixture('contains.py'), '{}', 'BOOM')
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
            self.assertEqual(code, 4, out)
            self.assertIn('---\nBOOM\n', out)
            self.assertIn(f'whittle: could not write {locked_out}: Permission denied', out)
            self.assertEqual(read(locked_out), b'old\n')
            self.assertCleanExit(out)

    def test_shrinking_a_folder_says_to_use_diff(self):
        os.makedirs(os.path.join(self.dir, 'adir'))
        code, out = whittle('shrink', os.path.join(self.dir, 'adir'), '--', PY, '-c', 'pass')
        self.assertEqual(code, 4)
        self.assertIn('is a folder; shrink takes one file', out)
        self.assertCleanExit(out)

    def test_a_nul_byte_in_an_env_dump_is_one_sentence(self):
        good, bad = self.write('good.env', b'A=1\n'), self.write('bad.env', b'A=1\nBAD=hi\x00there\nTRIGGER=1\n')
        code, out = whittle('diff', good, bad, '--env', '--', PY, '-c', 'pass')
        self.assertEqual(code, 4, out)
        self.assertIn('BAD holds a NUL byte', out)
        self.assertCleanExit(out)

    def test_missing_input(self):
        code, out = whittle('shrink', os.path.join(self.dir, 'nope.json'), '--', PY, '-c', 'pass')
        self.assertEqual(code, 4)
        self.assertIn('nope.json', out)
        self.assertCleanExit(out)

    def test_an_unreadable_subfolder_is_one_sentence(self):
        # walk() raises on an unreadable subfolder instead of silently leaving a gap; whittle ends cleanly, exit 1
        self.write('good/a.txt', 'ok\n')
        self.write('bad/a.txt', 'BOOM\n')
        self.write('bad/locked/secret.txt', 'x\n')
        locked = os.path.join(self.dir, 'bad', 'locked')
        if os.name == 'nt':
            user = os.environ['USERNAME']
            self.addCleanup(lambda: subprocess.run(['icacls', locked, '/remove:d', user], capture_output=True))
            subprocess.run(['icacls', locked, '/deny', f'{user}:(RD)'], check=True, capture_output=True)
        else:
            self.addCleanup(os.chmod, locked, stat.S_IRWXU)
            os.chmod(locked, 0)
        try:
            os.listdir(locked)
        except PermissionError:
            pass
        else:
            self.skipTest('folder permissions are not enforced here (root or sandbox)')
        code, out = whittle('diff', os.path.join(self.dir, 'good'), os.path.join(self.dir, 'bad'), '--', PY, '-c',
                            'import sys; sys.exit("BOOM" in open("a.txt").read())')
        self.assertEqual(code, 4, out)
        self.assertIn('whittle:', out)
        self.assertIn('locked', out)
        self.assertNotIn('target:', out)
        self.assertCleanExit(out)

    def test_flaky_input_is_refused(self):
        counter = self.state('count')
        code, out = whittle('shrink', self.write('x.txt', 'abc'), '-j', '1', '--', PY, fixture('flaky.py'), counter)
        self.assertEqual(code, 3)
        self.assertIn('ends in more than one way', out)
        self.assertCleanExit(out)

    def test_a_letters_only_name_that_changes_looks_flaky(self):
        # a quoted plain word stays in the fingerprint (it names a key), so a random letters-only name splits a failure
        script = self.write('rand.py', 'import random, string\n'
                                       'raise KeyError("".join(random.choice(string.ascii_letters) for _ in range(12)))\n')
        code, out = whittle('shrink', self.write('x.txt', 'abc'), '-j', '1', '--', PY, script)
        self.assertEqual(code, 3, out)
        self.assertIn('ends in more than one way', out)
        # `{}`: with none, an input the program never reads is said and not shrunk
        code, out = whittle('shrink', self.write('y.txt', 'abc'), '--match', 'KeyError', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertCleanExit(out)

    def test_good_equal_to_bad(self):
        path = self.write('same.toml', self.config_text())
        code, out = whittle('diff', path, path, '--', PY, fixture('config.py'), '{}')
        self.assertEqual(code, 3)
        self.assertIn('GOOD fails the same way too', out)
        self.assertCleanExit(out)

    def test_good_fails_too(self):
        good, bad = self.write('g.toml', self.config_text()), self.write('b.toml', self.config_text() + 'extra = 1\n')
        code, out = whittle('diff', good, bad, '--', PY, fixture('config.py'), '{}')
        self.assertEqual(code, 3)
        self.assertIn('GOOD fails the same way too', out)
        self.assertCleanExit(out)

    def config_text(self):
        return 'key1 = 1\nkey7 = -7\n'

    def test_usage_errors(self):
        for argv in (['shrink', '--', PY], ['shrink', 'a', 'b', '--', PY], ['diff', 'a', '--', PY], ['check', 'x', '--', PY],
                     ['check'], ['check', '--runs', '0', '--', PY], ['check', '-j', '0', '--', PY],
                     ['check', '--timeout', '0', '--', PY], ['check', '--timeout', '-1', '--', PY],
                     ['check', '--timeout', 'nan', '--', PY], ['check', '--timeout', 'inf', '--', PY],
                     ['check', '--timeout', 'soon', '--', PY], ['check', '--runs', '2.5', '--', PY],
                     ['check', '--max-runs', '-1', '--', PY]):
            code, out = whittle(*argv)
            self.assertEqual(code, 2, (argv, out))
            self.assertCleanExit(out)

    def test_a_bad_number_names_its_option(self):
        for argv, said in ((['--runs', '0'], '--runs must be at least 1'), (['-j', '-2'], '-j must be at least 1'),
                           (['--max-runs', '-1'], '--max-runs must be 0'), (['--timeout', 'nan'], '--timeout must be'),
                           (['--timeout', 'inf'], '--timeout must be'), (['--timeout', '0'], '--timeout must be'),
                           (['--timeout', '1e24'], 'at most 950,400'), (['--timeout', '950401'], 'at most 950,400'),
                           (['--runs', '1000000000000000000000000'], 'at most 100,000'),  # never ended
                           (['-j', '100000'], 'at most 256'),  # 100,000 processes at once on a long file
                           (['--env'], '--env works with diff only'), (['--max-runs', '5'], 'check runs the command')):
            # each is refused at once; 30 s, not 600: a whittle without the --runs ceiling commits ~4 GB a minute
            code, out = whittle('check', *argv, '--', PY, '-c', 'pass', timeout=30)
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
            self.assertCleanExit(out)

    def test_a_runaway_match_pattern_is_one_sentence(self):
        # (a+)+b on 40,000 a's backtracks for ages inside Python's regex engine: it used to hang whittle for good
        start = time.monotonic()
        done = subprocess.run([PY, WHITTLE, 'check', '--runs', '1', '--match', '(a+)+b', '--', PY, '-c',
                               "print('a' * 40000)"], capture_output=True, timeout=120)
        out = (done.stdout + done.stderr).decode('utf-8', 'replace')
        self.assertEqual(done.returncode, 2, out)
        self.assertIn("--match '(a+)+b' searched one output for over 10 s", out)
        self.assertLess(time.monotonic() - start, 60)
        self.assertCleanExit(out)

    def test_a_killed_whittle_leaves_no_search_behind(self):
        # whittle killed hard (no Ctrl-C, no clean-up) during a runaway --match: the helper process ends itself within
        # MATCH_LIMIT + 5 s of the search's start. Before, it ran on (12 minutes once, holding a test's pipes open).
        # (a+)+b on 30 a's takes about a minute here, so even a helper without that limit ends on its own.
        proc = subprocess.Popen([PY, WHITTLE, 'check', '--runs', '1', '--match', '(a+)+b', '--', PY, '-c',
                                 "print('a' * 30)"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        time.sleep(4)
        proc.kill()
        start = time.monotonic()
        proc.communicate(timeout=40)  # the pipe closes once every process holding it has ended
        self.assertLess(time.monotonic() - start, 25)

    def test_bad_match_patterns_are_one_sentence(self):
        for pattern, said in (('[', 'is not a valid regular expression'), ('', 'needs a pattern'),
                              ('a{5000000000}', 'is not a valid regular expression'),  # OverflowError
                              ('(' * 2000 + ')' * 2000, 'is not a valid regular expression')):  # RecursionError
            code, out = whittle('check', '--match', pattern, '--', PY, '-c', 'pass')
            self.assertEqual(code, 2, out)
            self.assertIn(said, out)
            self.assertCleanExit(out)
        code, out = whittle('check', '--match', 'x', '--any-failure', '--', PY, '-c', 'pass')
        self.assertEqual(code, 2, out)
        self.assertIn('not both', out)



class EveryLineTest(CliTest):
    """Under the fingerprints, every line an answer prints must be one the original printed."""
    CONFIG = ''.join(f'KEY{i}={i}\n' for i in range(30)) + 'SHARDS=0\n' + ''.join(f'OPT{i}=x\n' for i in range(9))

    def shrink(self, *flags):
        path = self.write('job.cfg', self.CONFIG)
        code, out = whittle('shrink', path, '-j', '4', '--', PY, fixture('shards.py'), *flags, '{}')
        return code, out, read(os.path.join(self.dir, f'job.{"whittled" if code == 0 else "unverified"}.cfg'))  # the name says which

    def test_a_new_line_above_the_same_last_line_is_searched_again(self):
        # a cmd.exe script: the last line was the target, and 0 bytes printed `Missing operand.` above it,
        # where the original printed `Divide by zero error.`: "verified"
        code, out, answer = self.shrink()
        self.assertEqual(code, 0, out)
        self.assertIn('0 bytes fail as the target, but the answer prints a line the original never did:\n'
                      '  answer:   Missing operand.\n', out)
        self.assertIn('so whittle searches again from the start, comparing every line too', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(answer.strip(), b'SHARDS=0')

    def test_an_answer_that_still_prints_a_new_line_is_not_verified_and_says_which(self):
        code, out, answer = self.shrink('--name')  # the saved answer's name has two dots
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: the answer fails as the target in 3/3 runs, but it prints a line the original '
                      'never did:\n  answer:   note: the configuration file name has two dots\n  original: ', out)
        self.assertNotIn('flaky', out)

    TWO_PHASE = ('import sys\n'
                 't = open(sys.argv[1], encoding="utf-8").read()\n'
                 'if len(t) < 400:\n'
                 '    print("extra unexpected diagnostic line")\n'
                 '    print("ERROR: failed")\n'
                 '    sys.exit(1)\n'
                 'if "KEEP" in t:\n'
                 '    print("normal header line")\n'
                 '    print("ERROR: failed")\n'
                 '    sys.exit(1)\n')

    def test_a_search_again_that_runs_out_of_runs_says_what_it_set_aside(self):
        # under --max-runs the search again stopped inside its first round, and the
        # report said `605 bytes -> 605 bytes; saved to blk.whittled.txt` while the file held the
        # 0 bytes it had set aside: the size line and the saved file must be the same bytes
        prog = self.write('two_phase.py', self.TWO_PHASE)
        blocks = ''.join(f'sec_{i:02d}:\n  a=1\n  b=2\n' for i in range(30))
        path = self.write('blk.txt', blocks + 'KEEP\n')
        for runs in (16, 40):  # both ways: out of runs, and with runs enough to shrink and verify
            code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--max-runs', str(runs),
                                '--', PY, prog, '{}')
            said = re.search(r'^605 bytes -> (\d+) bytes .*; saved to ', out, re.M)
            self.assertIsNotNone(said, out)
            kept = os.path.join(self.dir, 'blk.unverified.txt' if runs == 16 else 'blk.whittled.txt')  # not verified, or verified
            self.assertEqual(len(read(kept)), int(said[1]), out)
            if runs == 16:
                self.assertEqual(code, 1, out)
                self.assertIn('NOT verified', out)
                self.assertIn('the earlier search found 0 bytes, which was set aside', out)
            else:
                self.assertEqual(code, 0, out)
                self.assertLess(int(said[1]), 605, out)

    def test_a_search_again_runs_no_candidate_the_first_search_ran(self):
        # a search again began from the input and ran again what the first
        # search had run; its check is the first's and more, read from the same outcome
        # one file per run: appends to one shared log from 4 runs at once are not atomic on Windows (a short line
        # written over a longer one leaves its tail, e.g. `0a`, as a line no run wrote)
        log = os.path.join(self.dir, 'state', 'seen')
        os.makedirs(log)
        logged = self.write('logged.py', 'import os, runpy, sys, uuid\n'
                            'open(os.path.join(%r, uuid.uuid4().hex), "w").write(open(sys.argv[-1], "rb").read().hex())\n'
                            'sys.argv = sys.argv[1:]\n'
                            'runpy.run_path(sys.argv[0], run_name="__main__")\n' % log)
        path = self.write('job.cfg', self.CONFIG)
        # --timeout: under load a run past the timeout whittle sets itself is not remembered and may run again
        # later (Runner.again), which is not what this test is about
        code, out = whittle('shrink', path, '-j', '4', '--timeout', '60', '--', PY, logged, fixture('shards.py'), '{}')
        self.assertIn('so whittle searches again from the start, comparing every line too', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        with open(path, 'rb') as f:
            original = f.read().hex()
        with open(os.path.join(self.dir, 'job.whittled.cfg'), 'rb') as f:
            answer = f.read().hex()
        runs = collections.Counter(read(os.path.join(log, name)).decode() for name in os.listdir(log))
        del runs['']  # the empty candidate, as the one-line log's split() left it out: the first search's answer, checked
        again = {data: n for data, n in runs.items() if n > 1 and data not in (original, answer)}
        self.assertEqual(again, {}, out)  # the original and the answer run again on purpose


# a stand-in for a Go program (no Go on this machine), line for line as the fresh test's main.go: `n N` makes N nodes, `node I V`
# sets one, `edge A B` links two; an index past the end panics as Go does, naming the line of main.go it is on
GRAPH = r'''import sys
nodes = []  # Go's nil slice: length 0
def panic(message, line):
    sys.stderr.write(f"panic: runtime error: {message}\n\ngoroutine 1 [running]:\nmain.main()\n"
                     f"\t/home/build/graph/main.go:{line} +0x43e\nexit status 2\n")
    sys.exit(1)
def at(items, i, line):
    if not 0 <= i < len(items):
        panic(f"index out of range [{i}] with length {len(items)}", line)
    return items[i]
def number(word):
    try:
        return int(word)
    except ValueError:
        return 0  # strconv.Atoi's error is dropped
for text in open(sys.argv[1], encoding="utf-8").read().split("\n"):
    w = text.split()
    if not w:
        continue
    if w[0] == "n":
        nodes = [None] * number(at(w, 1, 32))
    elif w[0] == "node":
        i, v = number(at(w, 1, 35)), number(at(w, 2, 36))
        at(nodes, i, 37)
        nodes[i] = [v, None]
    elif w[0] == "edge":
        a, b = number(at(w, 1, 39)), number(at(w, 2, 40))
        source, to = at(nodes, a, 41), at(nodes, b, 41)
        if source is None:
            panic("invalid memory address or nil pointer dereference", 41)
        source[1] = to
print("total", sum(n[0] for n in nodes if n))
'''


class NumbersTest(CliTest):
    """An answer must say the original's numbers too: the fingerprints mask them, so `got 1005` and `got 0` read
    alike (three tries of the fresh test sets)."""

    def test_a_go_panic_with_other_indexes_is_searched_again_keeping_them(self):
        # a Go panic: `index out of range [12] with length 10` shrank to `edge 0 6`, which panics on the same line as
        # `[0] with length 0` (no nodes at all), and was verified
        lines = ['n 10'] + [f'node {i} {10 * i + 3}' for i in range(10)] + ['edge 1 2', 'edge 3 4', 'edge 12 3',
                                                                             'edge 5 6']
        path = self.write('graph.txt', '\n'.join(lines) + '\n')
        prog = self.write('graph.py', GRAPH)
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertIn('says other numbers than the original (whittle masks numbers when it compares errors):\n'
                      '  original: panic: runtime error: index out of range [12] with length 10', out)
        self.assertIn('comparing every line too, and the numbers of the error', out)
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        answer = read(os.path.join(self.dir, 'graph.whittled.txt'))
        ran = subprocess.run([PY, prog, os.path.join(self.dir, 'graph.whittled.txt')], capture_output=True)
        self.assertIn(b'index out of range [12] with length 10', ran.stderr, answer)

    def test_a_sum_that_comes_out_otherwise_is_not_a_bare_verified(self):
        # t26: a budget of 1005 against 1000 shrank to 0 bytes (`got 0`), "verified", and "does not depend on the
        # input"; every row is needed for 1005, so the answer is the whole file or NOT verified
        rows = 'amount\n' + ''.join(f'{100 + 5 * (i == 6)}\n' for i in range(10))
        path = self.write('budget.csv', rows)
        prog = self.write('budget.py', 'import csv, sys\n'
                          'total = sum(int(row["amount"]) for row in csv.DictReader(open(sys.argv[1])))\n'
                          'if total != 1000:\n'
                          '    raise ValueError(f"budget mismatch: expected 1000, got {total}")\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertIn('  original: ValueError: budget mismatch: expected 1000, got 1005', out)
        self.assertIn('  answer:   ValueError: budget mismatch: expected 1000, got 0', out)
        self.assertNotIn('does not depend on the input', out)
        if code == 0:  # verified only on an answer that still sums to 1005
            ran = subprocess.run([PY, prog, os.path.join(self.dir, 'budget.whittled.csv')], capture_output=True)
            self.assertIn(b'got 1005', ran.stderr, out)
        else:
            self.assertIn('NOT verified', out)

    def test_a_failed_check_leaves_the_whittled_name_before_searching_again(self):
        # the first answer fails the strict check (number check and whole-error check) and whittle searches again:
        # the failed answer must leave FILE.whittled.EXT before the second search starts, never staying there during it
        rows = 'amount\n0\n200\n0\n300\n0\n400\n0\n105\n'
        path = self.write('sales.csv', rows)
        whittled = os.path.join(self.dir, 'sales.whittled.csv')
        log = self.state('sales.log')
        prog = self.write('sales.py', (
            'import csv, os, sys\n'
            f'whittled, log = {whittled!r}, {log!r}\n'
            'p = sys.argv[1]\n'
            'raw = open(p, "rb").read()\n'
            'held = open(whittled, "rb").read().hex() if os.path.exists(whittled) else ""\n'
            'with open(log, "a", encoding="utf-8") as f:\n'
            '    f.write(f"{os.path.basename(p)}\\t{len(raw)}\\t{int(os.path.exists(whittled))}\\t{held}\\n")\n'
            'total = sum(int(row["amount"]) for row in csv.DictReader(open(p, encoding="utf-8")))\n'
            'if total != 1000:\n'
            '    raise ValueError(f"budget mismatch: expected 1000, got {total}")\n'
        ))
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle searches again from the start, comparing every line too, and the numbers of the error', out)
        entries = [line.split('\t') for line in read(log).decode('utf-8').splitlines()]
        first_check = [i for i, row in enumerate(entries) if row[0] == 'sales.whittled.csv' and int(row[1]) < 10]
        self.assertTrue(first_check, entries)
        # after the first check finishes, search_lined re-runs the original (full length) and then the second search runs
        orig_len = len(rows.encode('utf-8'))
        second_start = next(i for i in range(first_check[-1] + 1, len(entries))
                            if entries[i][0] != 'sales.whittled.csv' and int(entries[i][1]) == orig_len)
        second_check = next(i for i in range(second_start, len(entries)) if entries[i][0] == 'sales.whittled.csv')
        during_second = entries[second_start:second_check]
        self.assertGreaterEqual(len(during_second), 4, entries)
        self.assertEqual([row for row in during_second if row[2] != '0'], [],
                         f'sales.whittled.csv stayed on disk after the failed check: {during_second}')
        self.assertTrue(os.path.isfile(whittled), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'sales.unverified.csv')), out)

        # with an earlier sales.whittled.csv already there before whittle ran, a failed check puts it back too
        earlier = b'earlier verified\n'
        self.write('sales.whittled.csv', earlier)
        os.remove(log)
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        entries = [line.split('\t') for line in read(log).decode('utf-8').splitlines()]
        first_check = [i for i, row in enumerate(entries) if row[0] == 'sales.whittled.csv' and int(row[1]) < 10]
        second_start = next(i for i in range(first_check[-1] + 1, len(entries))
                            if entries[i][0] != 'sales.whittled.csv' and int(entries[i][1]) == orig_len)
        second_check = next(i for i in range(second_start, len(entries)) if entries[i][0] == 'sales.whittled.csv')
        during_second = entries[second_start:second_check]
        self.assertTrue(during_second, entries)
        self.assertTrue(all(row[3] == earlier.hex() for row in during_second),
                        f'earlier sales.whittled.csv was not restored after the failed check: {during_second}')

        # whole-error search-again path (strict=True) leaves the .whittled. name before steady() and the second search too
        key_data = ''.join(f'n{i}={i}\n' for i in range(3)) + 'alpha_' + 'k' * 40 + '=1\n'
        key_path = self.write('keys_in.txt', key_data)
        key_whittled = os.path.join(self.dir, 'keys_in.whittled.txt')
        key_log = self.state('keys.log')
        key_prog = self.write('keys_watch.py', (
            'import os, runpy, sys\n'
            f'whittled, log = {key_whittled!r}, {key_log!r}\n'
            'p = sys.argv[-1]\n'
            'with open(log, "a", encoding="utf-8") as f:\n'
            '    f.write(f"{os.path.basename(p)}\\t{os.path.getsize(p)}\\t{int(os.path.exists(whittled))}\\n")\n'
            'sys.argv = sys.argv[1:]\n'
            'runpy.run_path(sys.argv[0], run_name="__main__")\n'
        ))
        code, out = whittle('shrink', key_path, '-j', '1', '--runs', '2', '--', PY, key_prog, fixture('keys.py'), '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle searches again from the start, comparing whole errors', out)
        k_entries = [line.split('\t') for line in read(key_log).decode('utf-8').splitlines()]
        k_first = [i for i, row in enumerate(k_entries) if row[0] == 'keys_in.whittled.txt' and int(row[1]) == 0]
        self.assertTrue(k_first, k_entries)
        k_orig_len = len(key_data.encode('utf-8'))
        k_second_start = next(i for i in range(k_first[-1] + 1, len(k_entries))
                              if k_entries[i][0] != 'keys_in.whittled.txt' and int(k_entries[i][1]) == k_orig_len)
        k_second_check = next(i for i in range(k_second_start, len(k_entries))
                              if k_entries[i][0] == 'keys_in.whittled.txt')
        k_during = k_entries[k_second_start:k_second_check]
        self.assertGreaterEqual(len(k_during), 4, k_entries)
        self.assertEqual([row for row in k_during if row[2] != '0'], [],
                         f'keys_in.whittled.txt stayed on disk during whole-error second search: {k_during}')

    def test_a_hard_kill_during_second_search_leaves_no_whittled_file(self):
        # hard kill (SIGKILL / TerminateProcess) during the second search must leave only .unverified., never .whittled.
        rows = 'amount\n0\n200\n0\n300\n0\n400\n0\n105\n'
        path = self.write('sales.csv', rows)
        seen_check = self.state('seen_check')
        in_second = self.state('in_second')
        paused = self.state('paused')
        orig_len = len(rows.encode('utf-8'))
        prog = self.write('sales_kill.py', (
            'import csv, os, sys, time\n'
            f'seen_check, in_second, paused, orig_len = {seen_check!r}, {in_second!r}, {paused!r}, {orig_len}\n'
            'p = sys.argv[1]\n'
            'size = os.path.getsize(p)\n'
            'if os.path.basename(p) == "sales.whittled.csv":\n'
            '    open(seen_check, "w").close()\n'
            'elif os.path.exists(seen_check):\n'
            '    if size == orig_len:\n'
            '        open(in_second, "w").close()\n'
            '    elif os.path.exists(in_second):\n'
            '        open(paused, "w").close()\n'
            '        time.sleep(60)\n'
            'total = sum(int(row["amount"]) for row in csv.DictReader(open(p, encoding="utf-8")))\n'
            'if total != 1000:\n'
            '    raise ValueError(f"budget mismatch: expected 1000, got {total}")\n'
        ))
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', path, '-j', '1', '--runs', '2', '--', PY, prog, '{}'],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        deadline = time.monotonic() + 60
        while not os.path.exists(paused) and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(paused), 'never reached the second search')
        proc.kill()
        proc.communicate(timeout=30)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'sales.whittled.csv')),
                         'hard kill during second search left an unverified answer under .whittled.')
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'sales.unverified.csv')))

    def test_an_answer_verified_after_original_prints_same_line_is_still_saved_as_whittled(self):
        # if the first check sees a line the original had not printed yet (so it leaves .whittled.), and search_lined
        # then sees the original print that line too, settle() must still write the verified answer to .whittled.
        count = self.state('count', '0')
        path = self.write('note.txt', 'a\nb\nBOOM\nc\n')
        prog = self.write('late_line.py', (
            'import sys\n'
            f'c = {count!r}\n'
            'n = int(open(c).read()) + 1\n'
            'open(c, "w").write(str(n))\n'
            'if "BOOM" in open(sys.argv[1]).read():\n'
            '    if n > 4:\n'
            '        print("late warning: cache warmed")\n'
            '    raise ValueError("boom")\n'
        ))
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        whittled = os.path.join(self.dir, 'note.whittled.txt')
        self.assertTrue(os.path.isfile(whittled), out)
        self.assertEqual(read(whittled).strip(), b'BOOM', out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'note.unverified.txt')), out)

    def test_a_unittest_assertion_with_other_numbers_keeps_the_call_that_made_them(self):
        # t04: `AssertionError: 95 != 100` shrank to a test that no longer moved anything (`0 != 100`), verified
        test = self.write('test_store.py', 'import unittest\n\n\n'
                          'class Store:\n'
                          '    def __init__(self):\n        self.held = {}\n\n'
                          '    def add(self, key, qty):\n        self.held[key] = self.held.get(key, 0) + qty\n\n'
                          '    def move(self, other, key, qty):\n'
                          '        self.held[key] -= qty + (5 if qty >= 10 else 0)  # the bug\n'
                          '        other.add(key, qty)\n\n'
                          '    def total(self, key):\n        return self.held.get(key, 0)\n\n\n'
                          'class StoreTest(unittest.TestCase):\n'
                          '    def test_move_keeps_the_total(self):\n'
                          '        east, west = Store(), Store()\n'
                          '        east.add("bolts", 50)\n        west.add("bolts", 50)\n'
                          '        east.move(west, "bolts", 15)\n'
                          '        self.assertEqual(east.total("bolts") + west.total("bolts"), 100)\n\n'
                          '    def test_add(self):\n        s = Store()\n        s.add("a", 2)\n'
                          '        self.assertEqual(s.total("a"), 2)\n\n\n'
                          'unittest.main()\n')
        code, out = whittle('shrink', test, '--', PY, '{}')  # its first answer prints `Ran 1 test`: searched again
        self.assertEqual(code, 0, out)
        ran = subprocess.run([PY, os.path.join(self.dir, 'test_store.whittled.py')], capture_output=True)
        self.assertIn(b'AssertionError: 95 != 100', ran.stderr, out)

    def test_a_number_that_says_where_in_the_input_may_change(self):
        # a place moves as the input shrinks (jq's `line 21` was `line 4`), also where the input holds the word
        # `line` (read as copied from it, then the number was compared)
        path = self.write('cfg.json', '{\n' + ''.join(f'  "line{i}": {i},\n' for i in range(30))
                          + '  "column": "char",\n  "bad": nope\n}\n')
        code, out = whittle('shrink', path, '--', PY, '-c', 'import json, sys; json.load(open(sys.argv[1]))', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('Expecting value: line N column N (char N)', out)
        self.assertNotIn('says other numbers', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)

    def test_a_number_that_changes_from_run_to_run_may_change(self):
        # a request id the original's own runs do not agree on is no number of the failure
        path = self.write('rows.txt', ''.join(f'row {i}\n' for i in range(20)) + 'BAD\n')
        prog = self.write('req.py', 'import random, sys\n'
                          'if "BAD" in open(sys.argv[1]).read():\n'
                          '    raise ValueError(f"bad row in request {random.randrange(10**6, 10**7)} of the batch")\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('says other numbers', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'rows.whittled.txt')).strip(), b'BAD')


class MixedOutputCliTest(CliTest):
    """End to end, outputs that mix other lines into the failure (a linter naming the saved file, logs, banners,
    javac's detail lines, test ids holding the run folder, sets in random order, random tokens), JSON whose
    strings hold commas, and what diff and a second search report."""

    def test_saved_module_stem_verifies_and_new_module_fails(self):
        # a linter like pylint names the module it checks: `************* Module prog.whittled`
        linter = self.write(
            'pylint_sim.py',
            'import os, sys\n'
            'p = sys.argv[1]\n'
            'stem = os.path.splitext(os.path.basename(p))[0]\n'
            'text = open(p, encoding="utf-8").read()\n'
            'if "unit" in text:\n'
            '    print(f"************* Module {stem}")\n'
            '    print(f"{p}:1:0: E0602: Undefined variable \'unit\' (undefined-variable)")\n'
            '    sys.exit(2)\n',
        )
        path = self.write('prog.py', 'a = 1\nb = 2\nreturn text + unit\nc = 3\n')
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--', PY, linter, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'prog.whittled.py')), b'unit')

    def test_interleaved_info_logs_shrink_deterministically(self):
        # info log lines from several threads (java.util.logging and an ExecutorService) interleave differently each run
        prog = self.write(
            'logged.py',
            'import random, sys\n'
            'rows = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
            'order = list(enumerate(rows, 1))\n'
            'random.shuffle(order)\n'
            'for i, r in order:\n'
            '    sys.stderr.write("Dec 19, 2026 8:00:01 PM ConfigLoader handle\\n")\n'
            '    sys.stderr.write(f"INFO: row {i} tid={random.randint(10,99)} {r}\\n")\n'
            'if any("port=eighty" in r for r in rows):\n'
            '    sys.stderr.write(\n'
            '        "Exception in thread \\"main\\" java.lang.IllegalStateException: bad port\\n"\n'
            '        "\\tat ConfigLoader.main(ConfigLoader.java:62)\\n"\n'
            '        "Caused by: java.lang.NumberFormatException: For input string: \\"eighty\\"\\n"\n'
            '        "\\tat ConfigLoader.validate(ConfigLoader.java:34)\\n")\n'
            '    sys.exit(1)\n',
        )
        path = self.write('cfg.ini', 'host=10.0.0.1\nmode=prod\nport=eighty\nretries=3\n')
        code, out = whittle('shrink', path, '-j', '4', '--runs', '3', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'cfg.whittled.ini')).strip(), b'port=eighty')

    def test_first_error_holds_for_banner_and_webpack_shapes(self):
        # two error-report shapes whose first error was read wrong: Elm's banner and webpack's `ERROR in`
        elm_sim = self.write(
            'elm_sim.py',
            'import sys\n'
            'src = open(sys.argv[1], encoding="utf-8").read()\n'
            'errs = []\n'
            'if "BAD_ONE" in src:\n'
            '    errs.append("-- TYPE MISMATCH ------------- src/Main.elm\\n\\n"\n'
            '                "The 1st argument to `add` is wrong.\\n")\n'
            'if "BAD_TWO" in src:\n'
            '    errs.append("-- NAMING ERROR -------------- src/Main.elm\\n\\n"\n'
            '                "I cannot find a `missing` variable.\\n")\n'
            'if errs:\n'
            '    sys.stderr.write("\\n".join(errs))\n'
            '    sys.exit(1)\n',
        )
        p1 = self.write('Main.elm', 'ok = 1\nBAD_ONE\nmore = 2\nBAD_TWO\n')
        code, out = whittle('shrink', p1, '-j', '4', '--runs', '2', '--', PY, elm_sim, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('TYPE MISMATCH', out)
        self.assertEqual(read(os.path.join(self.dir, 'Main.whittled.elm')).strip(), b'BAD_ONE')

        wp_sim = self.write(
            'wp_sim.py',
            'import sys\n'
            'src = open(sys.argv[1], encoding="utf-8").read()\n'
            'errs = []\n'
            'if "FIRST_IMP" in src:\n'
            '    errs.append("ERROR in ./src/a.js\\nModule not found: Error: Can\'t resolve \'./first\'\\n")\n'
            'if "SECOND_IMP" in src:\n'
            '    errs.append("ERROR in ./src/b.js\\nModule not found: Error: Can\'t resolve \'./second\'\\n")\n'
            'if errs:\n'
            '    sys.stderr.write("\\n".join(errs) + f"\\nwebpack compiled with {len(errs)} errors\\n")\n'
            '    sys.exit(1)\n',
        )
        p2 = self.write('app.js', 'const a = 1;\nFIRST_IMP\nconst b = 2;\nSECOND_IMP\n')
        code, out = whittle('shrink', p2, '-j', '4', '--runs', '2', '--', PY, wp_sim, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'app.whittled.js')).strip(), b'FIRST_IMP')

    def test_javac_detail_lines_keep_the_real_missing_symbol(self):
        # javac: `import java.util.Lsit;` must not shrink to `import java.util;`
        javac_sim = self.write(
            'javac_detail.py',
            'import sys\n'
            'src = open(sys.argv[1], encoding="utf-8").read()\n'
            'if "import java.util.Lsit;" in src:\n'
            '    line = next(l for l in src.splitlines() if "Lsit" in l)\n'
            '    sys.stderr.write(f"{sys.argv[1]}:2: error: cannot find symbol\\n{line}\\n"\n'
            '                     "                ^\\n  symbol:   class Lsit\\n"\n'
            '                     "  location: package java.util\\n1 error\\n")\n'
            '    sys.exit(1)\n'
            'if "import java.util;" in src:\n'
            '    line = next(l for l in src.splitlines() if "java.util;" in l)\n'
            '    sys.stderr.write(f"{sys.argv[1]}:1: error: cannot find symbol\\n{line}\\n"\n'
            '                     "           ^\\n  symbol:   class util\\n"\n'
            '                     "  location: package java\\n1 error\\n")\n'
            '    sys.exit(1)\n',
        )
        src = 'import java.util.List;\nimport java.util.Lsit; // bug A: no such package\n' \
              'public class Prog {\n  int x = 1;\n}\n'
        path = self.write('Prog.java', src)
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--', PY, javac_sim, '{}')
        self.assertEqual(code, 0, out)
        ans = read(os.path.join(self.dir, 'Prog.whittled.java')).decode()
        self.assertIn('import java.util.Lsit;', ans, out)

    def test_second_search_running_out_of_budget_says_what_happened(self):
        # when --max-runs runs out in the second search before it shrinks anything,
        # never hand back the original as verified; explain what was set aside and why
        prog = self.write(
            'two_phase.py',
            'import sys\n'
            't = open(sys.argv[1], encoding="utf-8").read()\n'
            'if len(t) < 400:\n'
            '    print("extra unexpected diagnostic line")\n'
            '    print("ERROR: failed")\n'
            '    sys.exit(1)\n'
            'if "KEEP" in t:\n'
            '    print("normal header line")\n'
            '    print("ERROR: failed")\n'
            '    sys.exit(1)\n',
        )
        data = ''.join(f'row_{i:02d}=ok\n' for i in range(40)) + 'KEEP\n'
        path = self.write('big.txt', data)
        # enough runs for search 1 to reach 0 bytes (hits new line), then search 2 runs out fast
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--max-runs', '16',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertNotIn('\nverified:', out)
        self.assertIn('NOT verified:', out)
        self.assertIn('set aside', out)
        said = re.search(r'^\d+ bytes -> (\d+) bytes .*; saved to ', out, re.M)
        self.assertIsNotNone(said, out)
        self.assertEqual(len(read(os.path.join(self.dir, 'big.unverified.txt'))), int(said[1]), out)  # NOT verified

    def test_test_file_with_run_folder_in_nodeids_shrinks_and_verifies(self):
        # the test runner prints the run folder's path in its test ids
        runner_sim = self.write(
            'pytest_path_sim.py',
            'import os, sys\n'
            'p = sys.argv[1]\n'
            'try:\n'
            '    rel = os.path.relpath(p)\n'
            'except ValueError:  # another drive (CI: the checkout on D:, the temp folder on C:)\n'
            '    rel = os.path.abspath(p)\n'
            'src = open(p, encoding="utf-8").read()\n'
            'fails = []\n'
            'if "BUG_A" in src:\n'
            '    fails.append((f"{rel}::test_a", "KeyError: \'IT\'"))\n'
            'if "BUG_B" in src:\n'
            '    fails.append((f"{rel}::test_b", "ZeroDivisionError: division by zero"))\n'
            'if fails:\n'
            '    for nid, msg in fails:\n'
            '        print(f"FAILED {nid} - {msg}")\n'
            '    print(f"{len(fails)} failed in 0.01s")\n'
            '    sys.exit(1)\n',
        )
        path = self.write('tests/test_invoice.py', 'x = 1\n# BUG_A\ny = 2\n# BUG_B\n')
        code, out = whittle('shrink', path, '-j', '4', '--runs', '3', '--', PY, runner_sim, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        ans = read(os.path.join(self.dir, 'tests', 'test_invoice.whittled.py'))
        self.assertIn(b'BUG_A', ans)
        self.assertNotIn(b'BUG_B', ans)

    def test_work_folder_failure_is_refused_before_searching(self):
        # another whittle's work folder, gone mid-run, never becomes the target
        prog = self.write(
            'vanished.py',
            'import sys\n'
            'print("=========================== ERRORS ===========================")\n'
            'print("________________ ERROR collecting test session _________________")\n'
            'print("E   FileNotFoundError: [WinError 2] The system cannot find the file "'
            '"specified: \'C:\\\\Temp\\\\whittle-7epfwsnw\'")\n'
            'print("ERROR ..\\\\.. - FileNotFoundError: ...")\n'
            'sys.exit(2)\n',
        )
        path = self.write('test_x.py', 'def test_one(): assert False\n')
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 3, out)
        self.assertIn('whittle-7epfwsnw', out)
        self.assertNotIn('verified', out)
        self.assertNotIn('an empty input fails the same way', out)

    def test_diff_reports_other_revert_failure_and_prefers_clean_revert(self):
        # (1) a JSON hunk replacing 3 lines with 4 finds the 2-line port change and prints
        # what BAD - these failed with; (2) when a broken-revert subset competes with a clean one,
        # prefer the clean revert without dragging in an unrelated second bug
        app = self.write(
            'app.py',
            'import json, sys\n'
            'cfg = json.loads(open(sys.argv[1], encoding="utf-8").read())\n'
            's = cfg["server"]\n'
            'if not (1024 <= s["port"] <= 65535):\n'
            '    raise ValueError(f"port {s[\'port\']} is out of range")\n'
            'if s.get("debug"):\n'
            '    raise RuntimeError("debug must be off in production")\n',
        )
        good = self.write(
            'config/good.json',
            '{\n  "server": {\n    "port": 8080,\n    "hosts": ["10.0.0.1", "10.0.0.2"],\n'
            '    "debug": false\n  },\n  "db": {\n    "pool": 5\n  }\n}\n',
        )
        bad = self.write(
            'config/bad.json',
            '{\n  "server": {\n    "port": 80,\n    "hosts": ["10.0.0.1", "10.0.0.2", "10.0.0.9"],\n'
            '    "debug": true,\n    "timeout": 30\n  },\n  "db": {\n    "pool": 10\n  }\n}\n',
        )
        code, out = whittle('diff', good, bad, '-j', '4', '--runs', '2', '--', PY, app, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 5 changes cause it', out)
        self.assertIn('-     "port": 8080,\n    +     "port": 80,', out)
        self.assertIn('RuntimeError: debug must be off in production', out)
        self.assertNotIn('JSONDecodeError', out)
        # (2) coupled revert break (GOOD + {B=2} passes, BAD - {A=2} breaks syntax, BAD - {A=2,B=2} passes)
        pref = self.write(
            'pref.py',
            'import sys\n'
            't = open(sys.argv[1], encoding="utf-8").read()\n'
            'if "A=2" in t:\n'
            '    raise ValueError("target boom")\n'
            'if "A=1" in t and "B=2" in t and "C=2" in t:\n'
            '    raise SyntaxError("broken revert")\n',
        )
        g3 = self.write('g3.cfg', 'A=1\nB=1\nC=1\n')
        b3 = self.write('b3.cfg', 'A=2\nB=2\nC=2\n')
        code, out = whittle('diff', g3, b3, '-j', '1', '--runs', '2', '--', PY, pref, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        self.assertIn('so reverting just these ends this failure\n', out)
        self.assertNotIn('broken revert', out)

    def test_a_set_of_names_printed_in_a_random_order_is_one_failure(self):
        # names in braces that no quote or number marks (masking sorts quoted items and numbers itself) come
        # in another order every run; the original's runs would be five different failures, and no answer would match
        prog = self.write('names.py', 'import random, sys\n'
                          't = open(sys.argv[1], encoding="utf-8").read()\n'
                          'if "BOOM" in t:\n'
                          '    names = ["red", "green", "blue", "amber", "violet", "cyan"]\n'
                          '    random.shuffle(names)\n'
                          '    raise ValueError("unknown tags {" + ", ".join(names) + "}")\n')
        code, out = whittle('shrink', self.write('tags.txt', 'a' * 30 + 'BOOM' + 'b' * 30), '-j', '2', '--runs', '5',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'tags.whittled.txt')), b'BOOM')
        self.assertIn('verified: fails as the target in 5/5 runs', out)

    def test_random_token_with_echo_and_reordered_set_both_shrink_and_verify(self):
        # three searches that share nothing: they run side by side, each in a folder of its own
        # a message with a random token and a long echo of the input shrinks to the minimal input
        prog_a = self.write(
            'a/rand_echo.py',
            'import secrets, sys\n'
            't = open(sys.argv[1], encoding="utf-8").read()\n'
            'tok = "tok_" + secrets.token_hex(4) + "z"\n'
            'if "BOOM" in t:\n'
            '    raise ValueError(f"bad payload {t!r} at {tok}")\n',
        )
        p_a = self.write('a/echo.txt', 'a' * 30 + 'BOOM' + 'b' * 30)
        # long >120-char error with random tail token + echoed field triggers steady()+2nd search
        prog_long = self.write(
            'long/rand_long.py',
            'import json, secrets, sys\n'
            'd = json.loads(open(sys.argv[1], encoding="utf-8").read())\n'
            'if d.get("bad"):\n'
            '    tok = "req_" + secrets.token_hex(4)\n'
            '    sku = d.get("sku", "undefined")\n'
            '    raise ValueError(f"Payload rejected by strict tenant ingestion policy for '
            'organization workspace during async validation check: bad value on field for '
            'sku {sku!r} [span={tok}]")\n',
        )
        p_long = self.write('long/long.json', json.dumps({'pad': 'x' * 60, 'sku': 'ITEM-1', 'bad': 1}))
        # a set printed in another order by each process
        prog_e = self.write(
            'set/set_order.py',
            'import random, sys\n'
            't = open(sys.argv[1], encoding="utf-8").read()\n'
            'if "BAD" in t:\n'
            '    items = ["alpha", "beta", "gamma", "delta"]\n'
            '    random.shuffle(items)\n'
            '    s = "{" + ", ".join(repr(x) for x in items) + "}"\n'
            '    raise ValueError(f"missing required keys {s} in config")\n',
        )
        p_e = self.write('set/set.txt', 'ok1\nok2\nBAD\nok3\n')
        (code, out), (code_long, out_long), (code_e, out_e) = together(
            lambda: whittle('shrink', p_a, '-j', '2', '--runs', '3', '--', PY, prog_a, '{}'),
            lambda: whittle('shrink', p_long, '-j', '2', '--runs', '2', '--', PY, prog_long, '{}'),
            lambda: whittle('shrink', p_e, '-j', '2', '--runs', '3', '--', PY, prog_e, '{}'))
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'a', 'echo.whittled.txt')), b'BOOM')
        self.assertEqual(code_long, 0, out_long)
        self.assertIn('verified: fails as the target in 2/2 runs', out_long)
        self.assertIn(b'"sku"', read(os.path.join(self.dir, 'long', 'long.whittled.json')))
        self.assertEqual(code_e, 0, out_e)
        self.assertIn('verified: fails as the target in 3/3 runs', out_e)
        self.assertEqual(read(os.path.join(self.dir, 'set', 'set.whittled.txt')).strip(), b'BAD')

    def test_json_trailing_commas_shrink_even_when_strings_hold_commas(self):
        # a JSON file with `[,]` inside a string still drops the trailing commas outside strings
        prog = self.write(
            'jcheck.py',
            'import json, sys\n'
            'd = json.loads(open(sys.argv[1], encoding="utf-8").read())\n'
            'for row in d["items"]:\n'
            '    float(row["price"])\n',
        )
        data = json.dumps({
            'note': 'uses [,] syntax',
            'items': [{'sku': 'A', 'price': '1,50'}, {'sku': 'B', 'price': 2.0}],
        }, indent=2)
        path = self.write('p.json', data)
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        ans = read(os.path.join(self.dir, 'p.whittled.json'))
        self.assertEqual(ans, b'{"items":[{"price":","}]}', out)  # the bad price's comma, not an emptied price

    def test_asyncio_task_shrinks_and_single_line_json_drops_unused_fields(self):
        # asyncio's Task-N numbers: 12 tasks shrink to 1; and single-line JSON drops the fields it does not need
        # (two searches that share nothing: side by side, each in a folder of its own)
        async_prog = self.write(
            'async/async_app.py',
            'import asyncio, gc, json, sys\n'
            'rows = json.loads(open(sys.argv[1], encoding="utf-8").read())\n'
            'async def work(r):\n'
            '    if r.get("bad"):\n'
            '        raise ValueError("bad row")\n'
            'async def main():\n'
            '    tasks = [asyncio.create_task(work(r)) for r in rows]\n'
            '    await asyncio.sleep(0.02)\n'
            '    del tasks\n'
            '    gc.collect()\n'
            '    if any(r.get("bad") for r in rows):\n'
            '        sys.exit(1)\n'
            'asyncio.run(main())\n',
        )
        rows = [{'id': i, 'name': f'item_{i}'} for i in range(12)] + [{'id': 99, 'bad': True}]
        ap = self.write('async/tasks.json', json.dumps(rows, indent=2))
        jprog = self.write(
            'one/jone.py',
            'import json, sys\n'
            'd = json.loads(open(sys.argv[1], encoding="utf-8").read())\n'
            'if d.get("code") == 1 and d.get("msg") == "boom":\n'
            '    raise ValueError("disk full")\n',
        )
        jp = self.write('one/one.json',
                        '{"id":1,"code":1,"meta":{"a":"x","b":"y"},"msg":"boom","status":400}')
        (code, out), (code_one, out_one) = together(
            lambda: whittle('shrink', ap, '-j', '4', '--runs', '2', '--', PY, async_prog, '{}'),
            lambda: whittle('shrink', jp, '-j', '4', '--runs', '2', '--', PY, jprog, '{}'))
        self.assertEqual(code, 0, out)
        ans = json.loads(read(os.path.join(self.dir, 'async', 'tasks.whittled.json')))
        self.assertEqual(len(ans), 1, out)
        self.assertTrue(ans[0].get('bad'), ans)
        # single-line JSON: no `"":400` or `"":{}` remnants left behind
        self.assertEqual(code_one, 0, out_one)
        self.assertEqual(read(os.path.join(self.dir, 'one', 'one.whittled.json')),
                         b'{"code":1,"msg":"boom"}', out_one)


if __name__ == '__main__':
    unittest.main()
