"""whittle runs the input where it lives: the target is what the user's command does on the input
in its own folder, from the start folder; "verified" means the saved answer, run as saved beside
the original, fails as the target; the user's files are never lost or left changed, after a normal
end, Ctrl-C, or a hard kill (found at the next start).

Each test builds a small project in its own temp folder and runs whittle there, as a user would."""
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_cli import PY, WHITTLE, CliTest, fixture, read, remove  # noqa: E402
from whittlelib import places  # noqa: E402


def has_pytest():
    return subprocess.run([PY, '-c', 'import pytest'], capture_output=True).returncode == 0


def snapshot(folder, leave_out=()):
    """Every file under `folder` and a digest of its bytes, by relative path."""
    found = {}
    for top, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(top, name)
            relative = os.path.relpath(path, folder).replace(os.sep, '/')
            if relative not in leave_out:
                found[relative] = hashlib.sha256(read(path)).hexdigest()
    return found


JOB = ('import helpers\nrows = ["1", "2", "x", "4"]\nfor r in rows:\n    helpers.parse(r)\n'
       'print("ok")\n')
HELPERS = 'def parse(s):\n    return int(s)\n'
PYTEST = [PY, '-m', 'pytest', '-q', '-p', 'no:cacheprovider']


def private_temp(test):
    """Give `test`, and every whittle it starts, a temp folder of its own. whittle keeps the sessions of
    running whittles in the temp folder (places.SESSIONS), and any whittle's start puts back what a killed
    one left there; with the machine's shared temp folder, a whittle started elsewhere at that moment
    (another suite, a user's own run) recovered a test's killed session before the test's own next start
    could, and the test failed (seen 2026-12-20 with four suites running at once)."""
    temp = tempfile.mkdtemp(prefix='whittle-temp-')
    test.addCleanup(remove, temp)
    for patch in (mock.patch.dict(os.environ, {'TMP': temp, 'TEMP': temp, 'TMPDIR': temp}),
                  mock.patch.object(places, 'SESSIONS', os.path.join(temp, 'whittle.sessions'))):
        patch.start()
        test.addCleanup(patch.stop)


class PlacesTest(CliTest):
    def setUp(self):
        super().setUp()
        private_temp(self)

    def run_here(self, *args, timeout=600):
        """whittle run from the project folder, as a user would."""
        done = subprocess.run([PY, WHITTLE, *args], capture_output=True, cwd=self.dir,
                              timeout=timeout)
        return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace') \
            .replace('\r\n', '\n')

    def answer_runs(self, *cmd):
        """The saved answer, run by hand where whittle saved it: its exit code and output."""
        done = subprocess.run(list(cmd), capture_output=True, cwd=self.dir, timeout=120)
        return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace')

    def test_a_script_importing_a_file_beside_it_keeps_its_failure(self):
        # lead, 2026-12-19 (q12loc py): copied alone, job.py failed with ModuleNotFoundError
        # 'helpers'; whittle took that for the target, answered `import helpers` "verified", and
        # `python job.whittled.py` passed
        self.write('job.py', JOB)
        self.write('helpers.py', HELPERS)
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'job.py', '--', PY, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: ValueError: invalid literal for int()", out)
        self.assertIn('so whittle writes each candidate beside it (jw1.py, ...)', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(snapshot(self.dir, {'job.whittled.py'}), before)
        exit_code, said = self.answer_runs(PY, 'job.whittled.py')
        self.assertEqual(exit_code, 1, said)
        self.assertIn("ValueError: invalid literal for int() with base 10: 'x'", said)

    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_a_node_module_importing_one_beside_it_keeps_its_failure(self):
        # lead (q12loc js): copied alone, ERR_MODULE_NOT_FOUND was the target, and
        # `node main.whittled.mjs` passed
        self.write('main.mjs', 'import { parse } from "./lib.mjs";\nconst rows = ["1", "x"];\n'
                               'for (const r of rows) parse(r);\nconsole.log("ok");\n')
        self.write('lib.mjs', 'export function parse(s) { const n = Number(s); '
                              'if (Number.isNaN(n)) throw new TypeError("bad number: " + s); '
                              'return n; }\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'main.mjs', '--', 'node', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('TypeError: bad number: x', out.split('\n')[0])
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(snapshot(self.dir, {'main.whittled.mjs'}), before)
        exit_code, said = self.answer_runs('node', 'main.whittled.mjs')
        self.assertEqual(exit_code, 1, said)
        self.assertIn('TypeError: bad number: x', said)

    @unittest.skipUnless(has_pytest(), 'pytest is not installed')
    def test_a_test_file_using_a_conftest_fixture_keeps_its_failure(self):
        # lead (q12loc tests): copied alone, the fixture from tests/conftest.py was missing and
        # pytest's rootdir became the common parent of the start folder and the temp folder;
        # whittle answered an EMPTY file, "verified"
        self.write('tests/conftest.py', 'import pytest\n\n@pytest.fixture\ndef limit():\n'
                                        '    return 3\n')
        self.write('tests/test_x.py', 'def test_a(limit):\n    assert limit == 3\n\n'
                                      'def test_b(limit):\n    items = [1, 2, 3, 4]\n'
                                      '    assert len(items) <= limit, "too many items"\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'tests/test_x.py', '--', *PYTEST, '{}')
        self.assertIn('too many items', out.split('\n')[0], out)
        self.assertNotIn('an empty input fails the same way', out)
        self.assertEqual(code, 0, out)
        self.assertIn('verified', out)
        answer = [name for name in snapshot(self.dir) if name not in before]
        self.assertEqual(answer, ['tests/test_x_whittled.py'], out)  # importable, beside conftest
        self.assertIn('def test_b(limit)', read(os.path.join(self.dir, answer[0])).decode())
        self.assertEqual(snapshot(self.dir, set(answer)), before)
        exit_code, said = self.answer_runs(*PYTEST, answer[0])
        self.assertEqual(exit_code, 1, said)
        self.assertIn('too many items', said)

    @unittest.skipUnless(has_pytest(), 'pytest is not installed')
    def test_a_path_given_to_an_option_is_the_users_own(self):
        # lead (q12loc pytest-option): `--data {}` with the temp copy's path made pytest's rootdir
        # the common parent of the project and the temp folder, and the target a collection
        # FileNotFoundError, or nothing in 400 s
        self.write('conftest.py', 'def pytest_addoption(parser):\n'
                                  '    parser.addoption("--data", action="store")\n')
        self.write('test_app.py', 'import json\n\ndef load(request):\n'
                                  '    path = request.config.getoption("--data")\n'
                                  '    return json.load(open(path))["users"]\n\n'
                                  'def test_ages(request):\n    for u in load(request):\n'
                                  '        int(u["age"])\n')
        users = [{'name': f'U{i}', 'age': 'fifty' if i == 1 else 20 + i} for i in range(3)]
        self.write('users.json', json.dumps({'users': users}))
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'users.json', '--', *PYTEST, 'test_app.py', '--data',
                                  '{}')
        self.assertIn("test_app.py::test_ages: ValueError: invalid literal for int() with base N: "
                      "'fifty'", out.split('\n')[0], out)
        self.assertEqual(code, 0, out)
        self.assertEqual(snapshot(self.dir, {'users.whittled.json'}), before)
        self.assertIn('"fifty"', read(os.path.join(self.dir, 'users.whittled.json')).decode())
        exit_code, said = self.answer_runs(*PYTEST, 'test_app.py', '--data', 'users.whittled.json')
        self.assertEqual(exit_code, 1, said)
        self.assertIn("'fifty'", said)

    def test_a_build_into_the_start_folder_runs_one_at_a_time(self):
        # lead (q13build): build.py copies the input to built_prog.py in the start folder and
        # runs it; at the default -j the parallel runs read each other's built_prog.py: 902 runs,
        # a SyntaxError answer, NOT verified
        self.write('build.py', 'import shutil, sys, time\n'
                               'shutil.copy(sys.argv[1], "built_prog.py")\ntime.sleep(0.02)\n'
                               'exec(open("built_prog.py").read())\n')
        self.write('calc.py', 'exprs = ["(1)", "((3))", "7"]\n'
                              'total = sum(e.count("(") for e in exprs)\n'
                              'assert total < 3, "nesting budget exceeded"\n')
        self.write('built_prog.py', 'print("an old build of the user\'s")\n')  # must stay as is
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'calc.py', '-j', '4', '--', PY, 'build.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('the command writes into the folder it runs in (built_prog.py)', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(snapshot(self.dir, {'calc.whittled.py'}), before)  # the old build too
        exit_code, said = self.answer_runs(PY, 'build.py', 'calc.whittled.py')
        self.assertEqual(exit_code, 1, said)
        self.assertIn('nesting budget exceeded', said)

    def test_a_build_output_a_run_leaves_is_seen_by_the_next_as_yours_is(self):
        # a failed compile leaves the last run's `prog` behind (`cc -o prog {}; ./prog`). The lead's
        # rule (loc-r8, R1): no reset between runs, as the user's own runs see it; what whittle
        # says of the answer must then be what the user's next run of it in that folder shows
        self.write('make.py', 'import os, sys\nsrc = open(sys.argv[1]).read()\n'
                              'try:\n    compile(src, "x", "exec")\n'
                              '    open("prog.py", "w").write(src)\nexcept SyntaxError:\n'
                              '    pass\nif not os.path.exists("prog.py"):\n'
                              '    sys.exit("no prog")\nexec(open("prog.py").read())\n')
        self.write('in.py', 'a = (1,\n     2)\nx7 = 7\nassert x7 != 7, "7"\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'in.py', '--', PY, 'make.py', '{}')
        self.assertIn('one at a time', out)
        self.assertIn('your command made: prog.py; left as its runs left them', out)
        answer = 'in.whittled.py' if code == 0 else 'in.unverified.py'  # the name says which
        self.assertEqual(snapshot(self.dir, {answer, 'prog.py'}), before)
        exit_code, said = self.answer_runs(PY, 'make.py', answer)
        if code == 0:  # verified: the user's next run fails as the target too
            self.assertIn('verified: fails as the target in 3/3 runs', out)
            self.assertEqual(exit_code, 1, said)
            self.assertIn('AssertionError: 7', said)
        else:
            self.assertIn('NOT verified', out)

    def test_a_self_contained_input_keeps_its_parallel_runs(self):
        # nothing beside it matters and the command writes nothing: the search runs on copies,
        # side by side, as before
        path = self.write('in.txt', ''.join(f'line {i}\n' for i in range(40)) + 'BOOM\n')
        code, out = self.run_here('shrink', path, '-j', '4', '--', PY, fixture('contains.py'), '{}',
                                  'BOOM')
        self.assertEqual(code, 0, out)
        self.assertNotIn('one at a time', out)
        self.assertNotIn('beside it', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'BOOM')

    def slow_project(self, own_name=True):
        """A project whose script needs the file beside it (and, with `own_name`, its own name:
        then only candidates written in its place run as it does), each run taking 0.2 s, so a
        kill lands mid-search."""
        self.write('job.py', 'import os, time, helpers\ntime.sleep(0.2)\n'
                             + ('assert os.path.basename(__file__) == "job.py"\n' * own_name)
                             + ''.join(f'v{i} = helpers.parse("{i}")\n' for i in range(40))
                             + 'helpers.parse("x")\n')
        self.write('helpers.py', HELPERS)
        return snapshot(self.dir)

    def wait_for(self, proc, name):
        made = os.path.join(self.dir, name)
        deadline = time.monotonic() + 60
        while not os.path.exists(made) and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(made), f'whittle never made {name}')
        time.sleep(1.5)  # a few candidates in

    def test_a_hard_kill_leaves_the_original_restorable_and_the_next_start_puts_it_back(self):
        before = self.slow_project()
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--', PY, '{}'], cwd=self.dir,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'job.py' + places.BACKUP)
        proc.kill()  # TerminateProcess on Windows, SIGKILL elsewhere: no clean-up runs
        proc.communicate(timeout=60)
        backup = os.path.join(self.dir, 'job.py' + places.BACKUP)
        self.assertEqual(hashlib.sha256(read(backup)).hexdigest(), before['job.py'],
                         'the backup is the original')
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertEqual(code, 0, out)
        self.assertIn('job.py holding a candidate: it is back as it was', out)
        self.assertNotIn('whittle-killed', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)

    def test_a_hard_kill_leaves_copies_beside_the_input_that_the_next_start_removes(self):
        before = self.slow_project(own_name=False)
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '-j', '2', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'jw2.py')
        proc.kill()
        proc.communicate(timeout=60)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'jw1.py')))
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')
        self.assertEqual(code, 0, out)
        self.assertIn('copy(ies) of an input that a whittle killed earlier had left beside it', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)

    def test_ctrl_c_puts_the_original_back(self):
        before = self.slow_project()
        how = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' \
            else {'start_new_session': True}
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--', PY, '{}'], cwd=self.dir,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **how)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'job.py' + places.BACKUP)
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGINT)
        out = proc.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertIn(proc.returncode, (130, 128 + getattr(signal, 'SIGBREAK', 2)), out)
        self.assertNotIn('Traceback', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)

    def test_a_file_edited_after_a_kill_is_kept_when_the_original_comes_back(self):
        # the next start puts the original back; what the file held is kept beside it unless
        # whittle wrote it
        path = os.path.abspath(self.write('job.py', 'edited by hand after the kill\n'))
        self.write('job.py' + places.BACKUP, JOB)
        said = places.restore(path, path + places.BACKUP, ['0' * 64])
        self.assertIn('is back as it was; what it held since is kept in', said)
        self.assertEqual(read(path).decode(), JOB)
        self.assertEqual(read(path + '.whittle-killed'), b'edited by hand after the kill\n')
        self.assertFalse(os.path.exists(path + places.BACKUP))
        self.write('job.py', 'candidate')  # one whittle wrote: no copy kept
        self.write('job.py' + places.BACKUP, JOB)
        said = places.restore(path, path + places.BACKUP, [places.digest(b'candidate')])
        self.assertNotIn('kept', said)
        self.assertEqual(read(path).decode(), JOB)

    def test_an_empty_file_left_by_a_kill_mid_write_is_not_kept(self):
        # write_file opens the input's place with 'wb' (emptied at once) and fills it at close: a kill in between
        # (seen once on a Windows CI runner) leaves an empty file that is neither candidate the session noted
        path = os.path.abspath(self.write('job.py', ''))
        self.write('job.py' + places.BACKUP, JOB)
        noted = [places.digest(b'candidate 1'), places.digest(b'candidate 2')]
        said = places.restore(path, path + places.BACKUP, noted)
        self.assertIn('is back as it was', said)
        self.assertNotIn('kept', said)
        self.assertEqual(read(path).decode(), JOB)
        self.assertFalse(os.path.exists(path + '.whittle-killed'))
        self.assertFalse(os.path.exists(path + places.BACKUP))

    def test_a_target_naming_a_whittle_work_folder_is_refused(self):
        # tester: with two whittles at once pytest walked the other's vanished folder;
        # `FileNotFoundError ... whittle-xxxx` became the target and once an EMPTY answer was
        # printed as verified
        folder = os.path.join(tempfile.gettempdir(), 'whittle-abcd1234')
        self.write('in.txt', 'a\nb\n')
        code, out = self.run_here('shrink', 'in.txt', '--', PY, '-c',
                                  f'import sys; sys.exit("FileNotFoundError: " + {folder!r})')
        self.assertEqual(code, 3, out)
        # the base's trust() refuses it first (`failed on a whittle work folder`); places'
        # names_work_folder is the second line for a target whose whole text names it
        self.assertRegex(out, r'(names|failed on) a whittle work folder \(whittle-abcd1234\)')
        self.assertRegex(out, "whittle caused it|that failure is whittle's doing")
        self.assertNotIn('verified', out)

    def test_diff_of_two_single_files_runs_where_they_are(self):
        # the mixed candidate ran from a temp copy: a GOOD/BAD pair whose script imports a file
        # beside them
        self.write('helpers.py', HELPERS)
        self.write('good.py', 'import helpers\nfor r in ["1", "2", "3"]:\n    helpers.parse(r)\n')
        self.write('bad.py', 'import helpers\nfor r in ["1", "x", "3"]:\n    helpers.parse(r)\n'
                             'print(1)\n')
        before = snapshot(self.dir)
        code, out = self.run_here('diff', 'good.py', 'bad.py', '--', PY, '{}')
        self.assertIn('target: exit 1: ValueError', out.split('\n')[0], out)
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle writes each candidate in its place', out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertEqual(snapshot(self.dir), before)


class KilledSiblingTest(unittest.TestCase):
    """What the next start does with the copies a hard-killed whittle left beside an input. The kill
    lands anywhere: after the session note names the next candidate but before it is written (the
    copy holds the one before), or as the write opens the file (the copy is empty). CI under load
    (run 50573266187) kept such a copy and called it 'edited since'."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-test-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def copy(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def test_a_copy_holding_the_candidate_before_the_noted_one_or_nothing_is_removed(self):
        before, cut = self.copy('jw1.py', b'print(1)\n'), self.copy('jw2.py', b'')
        written = {before: [places.digest(b'print(1)\n'), places.digest(b'print(2)\n')],
                   cut: [places.digest(b'print(3)\n')]}
        said = places.remove_siblings([before, cut], (), written)
        self.assertFalse(os.path.exists(before), said)
        self.assertFalse(os.path.exists(cut), said)
        self.assertIn('removed 2 copy(ies)', said)

    def test_a_copy_holding_anything_else_is_kept_and_named(self):
        edited, theirs = self.copy('jw1.py', b'mine now\n'), self.copy('jw2.py', b'')
        written = {edited: [places.digest(b'print(1)\n'), places.digest(b'print(2)\n')]}
        said = places.remove_siblings([edited, theirs], (), written)  # jw2.py: listed, never written
        self.assertEqual(read(edited), b'mine now\n')
        self.assertTrue(os.path.exists(theirs), said)
        self.assertIn('holds something else now', said)

    def test_a_session_from_an_older_whittle_with_one_digest_still_works(self):
        left = self.copy('jw1.py', b'print(1)\n')
        said = places.remove_siblings([left], (), {left: places.digest(b'print(1)\n')})
        self.assertFalse(os.path.exists(left), said)

    def test_each_write_notes_the_candidate_before_it_too(self):
        siblings = places.Siblings(os.path.join(self.dir, 'job.py'))

        class Ran:
            def run(self, path, alias=None):
                return path

        try:
            first = siblings.run(Ran(), b'print(1)\n')
            siblings.run(Ran(), b'print(2)\n')
            with open(siblings.session.path, 'rb') as f:
                noted = json.loads(f.read().decode())
        finally:
            siblings.remove()
        self.assertEqual(noted['written'][os.path.abspath(first)],
                         [places.digest(b'print(1)\n'), places.digest(b'print(2)\n')])


if __name__ == '__main__':
    unittest.main()
