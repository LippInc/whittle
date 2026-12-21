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


def isolated(test):
    """Give `test`, and every whittle it starts, a temp folder of its own (TEMP, TMP, TMPDIR).
    whittle keeps the sessions of running whittles in the temp folder (places.SESSIONS), and any
    whittle's start puts back what a killed one left there; with the machine's shared temp folder,
    a whittle started elsewhere at that moment (another suite, a user's own run) recovered a test's
    killed session before the test's own next start could. Sets `test.temp`, `test.env` (for the
    whittles it starts) and `test.sessions`; in this process too (os.environ, places.SESSIONS)."""
    test.temp = tempfile.mkdtemp(prefix='whittle-temp-')
    test.addCleanup(remove, test.temp)
    test.env = dict(os.environ, TEMP=test.temp, TMP=test.temp, TMPDIR=test.temp)
    test.sessions = os.path.join(test.temp, 'whittle.sessions')
    for patch in (mock.patch.dict(os.environ, {'TMP': test.temp, 'TEMP': test.temp,
                                               'TMPDIR': test.temp}),
                  mock.patch.object(places, 'SESSIONS', test.sessions)):
        patch.start()
        test.addCleanup(patch.stop)


private_temp = isolated


class PlacesTest(CliTest):
    def setUp(self):
        super().setUp()
        isolated(self)

    def run_here(self, *args, timeout=600, env=None):
        """whittle run from the project folder, as a user would."""
        done = subprocess.run([PY, WHITTLE, *args], capture_output=True, cwd=self.dir,
                              timeout=timeout, env=env or self.env)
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
        # an old build of the user's: the build rewrites it, as the user's own run does, and
        # whittle leaves it as the last run left it and names it
        self.write('built_prog.py', 'print("an old build of the user\'s")\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'calc.py', '-j', '4', '--', PY, 'build.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('the command writes into the folder it runs in (built_prog.py)', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn('built_prog.py changed while whittle ran', out)
        self.assertEqual(snapshot(self.dir, {'calc.whittled.py', 'built_prog.py'}),
                         {k: v for k, v in before.items() if k != 'built_prog.py'})
        exit_code, said = self.answer_runs(PY, 'build.py', 'calc.whittled.py')
        self.assertEqual(exit_code, 1, said)
        self.assertIn('nesting budget exceeded', said)

    def test_a_build_output_a_run_leaves_is_seen_by_the_next_as_yours_is(self):
        # a failed compile leaves the last run's `prog` behind (`cc -o prog {}; ./prog`). The lead's
        # rule: no reset between runs, as the user's own runs see it; what whittle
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
        self.assertIn('prog.py changed while whittle ran', out)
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
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--in-place', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=self.env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'job.py' + places.BACKUP)
        proc.kill()  # TerminateProcess on Windows, SIGKILL elsewhere: no clean-up runs
        proc.communicate(timeout=60)
        backup = os.path.join(self.dir, 'job.py' + places.BACKUP)
        self.assertEqual(hashlib.sha256(read(backup)).hexdigest(), before['job.py'],
                         'the backup is the original')
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertEqual(code, 0, out)
        self.assertIn('job.py holding a candidate or what its command wrote there: it is back as '
                      'it was', out)
        self.assertNotIn('whittle-killed', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)

    def test_a_hard_kill_leaves_copies_beside_the_input_that_the_next_start_removes(self):
        before = self.slow_project(own_name=False)
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '-j', '2', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=self.env)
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
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--in-place', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=self.env, **how)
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
        said, done = places.restore(path, path + places.BACKUP, ['0' * 64])
        self.assertTrue(done)
        self.assertIn('is back as it was; what it held since is kept in', said)
        self.assertEqual(read(path).decode(), JOB)
        self.assertEqual(read(path + '.whittle-killed'), b'edited by hand after the kill\n')
        self.assertFalse(os.path.exists(path + places.BACKUP))
        self.write('job.py', 'candidate')  # one whittle wrote: no copy kept
        self.write('job.py' + places.BACKUP, JOB)
        said, _ = places.restore(path, path + places.BACKUP, [places.digest(b'candidate')])
        self.assertNotIn('kept', said)
        self.assertEqual(read(path).decode(), JOB)

    def test_a_killed_whittle_whose_input_holds_someone_elses_change_keeps_both(self):
        # the session said FILE holds a change that was not the command's (parked): the next
        # start leaves it and puts the original beside it, never over it
        path = os.path.abspath(self.write('job.py', 'FORMATTED ONCE\n'))
        self.write('job.py' + places.BACKUP, JOB)
        said, done = places.restore(path, path + places.BACKUP, [], parked=True)
        self.assertTrue(done, said)
        self.assertEqual(read(path), b'FORMATTED ONCE\n')
        self.assertEqual(read(path + '.whittle-original').decode(), JOB)
        self.assertFalse(os.path.exists(path + places.BACKUP))
        self.assertIn('job.py.whittle-original', said)

    def test_a_backup_a_kill_cut_short_is_never_put_at_the_input(self):
        path = os.path.abspath(self.write('job.py', 'CORRUPTED_BY_CMD\n'))
        self.write('job.py' + places.BACKUP, JOB[:20])  # half of it
        said, done = places.restore(path, path + places.BACKUP, [],
                                    original=places.digest(JOB.encode()))
        self.assertEqual(read(path), b'CORRUPTED_BY_CMD\n', said)
        self.assertEqual(read(path + places.BACKUP).decode(), JOB[:20])
        self.assertIn('does not hold all of the original', said)

    def test_your_edit_after_the_last_run_of_a_command_that_rewrites_its_input_is_kept(self):
        # put_back itself must see the edit: it lands after the last run, when no run checks
        original = b'row 1\nrow 2 BUG\n'
        path = os.path.abspath(self.write('in.txt', original))
        place = places.Original(path)
        place.whole = original
        self.write('in.txt', 'REWRITTEN BY THE COMMAND\n')  # what the first run did
        self.assertTrue(place.first_ran(original, os.stat(path).st_mode))
        self.assertEqual(read(path), original)  # given back for the next run
        mine = b'MY EDIT, a longer line than the original\n'
        self.write('in.txt', mine)
        said = place.put_back()
        self.assertEqual(read(path), mine, said)
        self.assertEqual(read(path + places.BACKUP), original, said)
        self.assertIn('in.txt.whittle-backup', said)

    def test_an_input_a_kill_left_changed_during_the_first_run_is_back_at_the_next_start(self):
        # no backup yet: the copy in whittle's temp folder is what the next start puts back
        original = b'row 1\nrow 2 BUG\n'
        path = os.path.abspath(self.write('in.txt', original))
        place = places.Original(path)
        place.whole, place.times = original, (1_000_000_000, 1_000_000_000)
        place.start_mode = os.stat(path).st_mode
        place.keep_copy(original)
        self.write('in.txt', 'REWRITTEN BY THE COMMAND\n')  # the first run's doing, then the kill
        place.session.file.close()  # a kill: the lock goes, the session file stays
        said = '\n'.join(places.recover())
        self.assertEqual(read(path), original, said)
        self.assertEqual(os.stat(path).st_mtime_ns, 1_000_000_000, said)
        self.assertIn('it is back as it was', said)
        self.assertEqual(read(path + '.whittle-killed'), b'REWRITTEN BY THE COMMAND\n', said)
        self.assertFalse(os.path.exists(place.copy), said)
        self.assertFalse(os.path.isdir(self.sessions) and os.listdir(self.sessions), said)

    def test_a_running_whittle_s_copy_of_its_input_survives_another_start(self):
        # the copy kept during the original's first run sits beside the session file (FILE.original): another
        # whittle's start took it for a dead session and deleted it, or crashed (exit 70) on a JSON-list input
        for name, original in (('in.json', b'[1, 2, 3]\n'), ('in.txt', b'row 1\nrow 2 BUG\n')):
            path = os.path.abspath(self.write(name, original))
            place = places.Original(path)
            place.whole, place.times = original, (1_000_000_000, 1_000_000_000)
            place.start_mode = os.stat(path).st_mode
            place.keep_copy(original)  # this whittle's first run goes on: its session stays locked
            self.addCleanup(place.session.close)
            said = places.recover()  # another whittle starts now
            self.assertEqual(said, [], name)
            self.assertEqual(read(place.copy), original, name)
            self.assertTrue(os.path.exists(place.session.path), name)

    def test_a_session_made_at_the_same_moment_as_another_start_survives_it(self):
        # Session() makes its file (mkstemp), then locks it: another whittle's start in between found an empty,
        # unlocked session, took it for a killed whittle's and deleted it (Linux, macOS), so a hard kill of the
        # first whittle later left nothing for the next start to put back (why-check 2026-12-21, Q4)
        real, seen = places.lock, []

        def another_start_first(f):
            if not seen:
                seen.append(places.recover())  # the second whittle starts in the window
                seen.append(places.running_on(os.path.join(self.dir, 'in.txt')))
            return real(f)
        with mock.patch.object(places, 'lock', another_start_first):
            session = places.Session()
        self.addCleanup(session.close)
        self.assertEqual(seen, [[], False])
        self.assertTrue(os.path.exists(session.path))
        session.note({'input': os.path.join(self.dir, 'in.txt')})
        self.assertEqual(os.listdir(self.sessions), [os.path.basename(session.path)])

    def test_an_empty_session_a_killed_whittle_left_goes_once_it_is_old(self):
        # the other side of the same-moment rule: a whittle killed between mkstemp and its first note left an
        # empty session with nothing to put back; a start a minute later removes it, one at once does not
        os.makedirs(self.sessions, exist_ok=True)
        left = os.path.join(self.sessions, 'tmpkilled.json')
        open(left, 'wb').close()
        self.assertEqual(places.recover(), [])
        self.assertTrue(os.path.exists(left))
        old = time.time() - places.JUST_MADE - 5
        os.utime(left, (old, old))
        self.assertEqual(places.recover(), [])
        self.assertFalse(os.path.exists(left))

    def test_a_session_file_holding_other_json_never_stops_a_start(self):
        # every start reads the whole sessions folder: a file there holding a list, a string, a number or null
        # (another program's, a hand edit) was an internal error, exit 70, on every whittle until removed
        def plant():
            os.makedirs(self.sessions, exist_ok=True)
            for name, junk in (('0-list.json', b'[1, 2]'), ('0-text.json', b'"text"'),
                               ('0-number.json', b'3'), ('0-null.json', b'null')):
                with open(os.path.join(self.sessions, name), 'wb') as f:
                    f.write(junk)
        plant()
        self.assertEqual(places.recover(), [])
        self.assertFalse(os.path.isdir(self.sessions) and os.listdir(self.sessions))
        plant()
        path = self.write('in.txt', 'a\nb\nBOOM\n')
        code, out = self.run_here('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertNotIn('internal error', out)

    def killed_in_its_first_run(self, path, original):
        """A whittle hard-killed during the original's first run at `path`: its session and its copy of
        the input stay in temp, unlocked. Returns the copy's path."""
        place = places.Original(path)
        place.whole, place.times = original, (1_000_000_000, 1_000_000_000)
        place.start_mode = os.stat(path).st_mode
        place.keep_copy(original)
        self.addCleanup(place.session.close)
        place.session.file.close()  # what a hard kill leaves: the lock is gone, the files stay
        return place.copy

    def test_a_killed_first_run_s_copy_is_never_lost_to_another_whittle_s_backup(self):
        # a second whittle, started on FILE during the first one's first run (no backup yet), kept the
        # command's rewrite as FILE.whittle-backup; the first was hard-killed; the next start took that
        # backup for the first one's, found it did not hold its original, and deleted its copy: the
        # original was in no file at all
        original, rewrite = b'row 1\nrow 2 BUG\n', b'formatted\n'
        path = os.path.abspath(self.write('in.txt', original))
        self.killed_in_its_first_run(path, original)
        for name in (path, path + places.BACKUP):  # the command's rewrite, and the other's backup of it
            with open(name, 'wb') as f:
                f.write(rewrite)
        said = places.recover()
        self.assertEqual(read(path), original, said)
        self.assertEqual(read(path + places.BACKUP), rewrite, said)  # the other whittle's, left alone

    def test_a_second_whittle_on_an_input_in_its_first_run_is_refused(self):
        # started while another whittle's first run of the command went on at FILE, a second one read
        # what that run left there as the original and shrank it (an answer about the wrong input)
        path = os.path.abspath(self.write('in.txt', 'a\nb\nBOOM\n'))
        original = read(path)
        place = places.Original(path)
        place.whole, place.times = original, (1_000_000_000, 1_000_000_000)
        place.start_mode = os.stat(path).st_mode
        place.keep_copy(original)  # the first whittle's first run goes on: its session stays locked
        self.addCleanup(place.session.close)
        code, out = self.run_here('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 4, out)
        self.assertIn('another whittle is running its first run of the command on', out)
        self.assertEqual(read(path), original)
        self.assertFalse(os.path.lexists(path + places.BACKUP))
        self.assertEqual(read(place.copy), original)

    def test_a_killed_first_run_whose_input_cannot_be_read_never_stops_a_start(self):
        # FILE became a folder (or is held open without sharing): reading it raised in every start,
        # so every whittle on the machine stopped with exit 4, whatever file it was given
        original = b'row 1\nrow 2 BUG\n'
        path = os.path.abspath(self.write('in.txt', original))
        copy = self.killed_in_its_first_run(path, original)
        os.remove(path)
        os.mkdir(path)
        said = places.recover()
        self.assertTrue(any('could not be put back' in line for line in said), said)
        self.assertEqual(read(copy), original)  # kept: the next start tries again
        other = self.write('other.txt', 'a\nb\nBOOM\n')
        code, out = self.run_here('shrink', other, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertEqual(code, 0, out)
        self.assertIn('could not be put back', out)

    def test_a_session_file_naming_files_whittle_did_not_make_touches_none(self):
        # a session file is a note of whittle's own files; one naming any other file as its copy had
        # that file deleted by the next start, and one naming any file as its backup had it renamed
        # over the input; wrong-typed fields (a list for a path, a number for a list) were exit 70
        os.makedirs(self.sessions, exist_ok=True)
        files = {name: os.path.abspath(self.write(name, f'{name} is mine\n'))
                 for name in ('in.txt', 'thesis.tex', 'notes.txt')}
        target, victim, other = files['in.txt'], files['thesis.tex'], files['notes.txt']
        plants = [{'input': target, 'copy': victim, 'original': '0' * 64},
                  {'input': target, 'backup': other},
                  {'input': target, 'backup': ['x']}, {'input': target, 'kept': 5},
                  {'input': 5}, {'input': target, 'written': 3}, {'input': target, 'copy': 7},
                  {'siblings': 'abc'}, {'input': target, 'copy': victim, 'times': 'x', 'mode': 'y'}]
        for n, plant in enumerate(plants):
            with open(os.path.join(self.sessions, f'0-{n}.json'), 'w') as f:
                json.dump(plant, f)
        places.recover()
        for name, path in files.items():
            self.assertEqual(read(path), f'{name} is mine\n'.encode(), name)
        self.assertFalse(os.path.isdir(self.sessions) and os.listdir(self.sessions))

    @unittest.skipIf(os.name == 'nt', 'POSIX: the temp folder is shared by every user')
    def test_another_user_s_session_file_is_left_alone(self):
        # in /tmp another user could leave a session file naming your files: it is not yours, so it is
        # neither acted on nor removed
        original = b'row 1\nrow 2 BUG\n'
        path = os.path.abspath(self.write('in.txt', original))
        copy = self.killed_in_its_first_run(path, original)
        with open(path, 'wb') as f:
            f.write(b'formatted\n')
        with mock.patch.object(os, 'geteuid', return_value=os.geteuid() + 1):
            self.assertEqual(places.recover(), [])
        self.assertEqual(read(path), b'formatted\n')
        self.assertEqual(read(copy), original)

    def test_an_input_brought_back_after_a_run_deleted_it_has_its_own_mode(self):
        original = b'row 1\nrow 2 BUG\n'
        path = os.path.abspath(self.write('in.txt', original))
        os.chmod(path, 0o400 if os.name == 'nt' else 0o750)  # read-only is all Windows keeps
        self.addCleanup(lambda: os.path.exists(path) and os.chmod(path, 0o600))
        place = places.Original(path)
        place.whole, place.start_mode = original, os.stat(path).st_mode
        os.chmod(path, 0o600)
        os.remove(path)  # a later run of the command deleted it
        said = place.unguarded()
        self.assertEqual(read(path), original, said)
        self.assertEqual(os.stat(path).st_mode & 0o777, place.start_mode & 0o777, said)

    def test_a_whole_backup_a_kill_left_before_its_rename_is_put_back(self):
        path = os.path.abspath(self.write('job.py', 'CORRUPTED_BY_CMD\n'))
        self.write('job.py' + places.BACKUP + '.partial', JOB)  # whole: killed before its rename
        said, done = places.restore(path, path + places.BACKUP,
                                    [places.digest(b'CORRUPTED_BY_CMD\n')],
                                    original=places.digest(JOB.encode()))
        self.assertTrue(done, said)
        self.assertEqual(read(path).decode(), JOB, said)
        self.assertNotIn('part of it', said)
        self.assertFalse(os.path.exists(path + places.BACKUP + '.partial'), said)

    def test_an_empty_file_left_by_a_kill_mid_write_is_not_kept(self):
        # write_file opens the input's place with 'wb' (emptied at once) and fills it at close: a kill in between
        # (seen once on a Windows CI runner) leaves an empty file that is neither candidate the session noted
        path = os.path.abspath(self.write('job.py', ''))
        self.write('job.py' + places.BACKUP, JOB)
        noted = [places.digest(b'candidate 1'), places.digest(b'candidate 2')]
        said, done = places.restore(path, path + places.BACKUP, noted)
        self.assertTrue(done, said)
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
        code, out = self.run_here('diff', 'good.py', 'bad.py', '--in-place', '--', PY, '{}')
        self.assertIn('target: exit 1: ValueError', out.split('\n')[0], out)
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle writes each candidate in its place', out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertEqual(snapshot(self.dir), before)


# needs helpers.py beside it and its own name; copied alone it says so in a line of its own and
# then fails as it does where it is (so "fails otherwise" must name that line)
OWN = ('import os\nif not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)),'
       ' "helpers.py")):\n    print("note: no helpers.py beside, using int")\n'
       'assert os.path.basename(__file__) == "job.py", "renamed"\n\n\n'
       'def parse(s):\n    return int(s)\n\n\n'
       + ''.join(f'v{i} = parse("{i}")\n' for i in range(12)) + 'parse("x")\n')
# a test that imports src/kvparse.py by its name, run by a plain python script (no `{}`: each
# candidate goes on stdin, which nothing reads); not parser.py, since Python 3.9 has a built-in
# module `parser` that an import of parser.py gets
PARSER = ('def parse_pair(text):\n    key, value = text.split("=")\n'
          '    return key.strip(), value.strip()\n\n\n'
          'def parse_lines(text):\n    out = {}\n    for line in text.splitlines():\n'
          '        if not line.strip() or line.startswith("#"):\n            continue\n'
          '        key, value = parse_pair(line)\n        out[key] = value\n    return out\n\n\n'
          'def total(values):\n    return sum(int(v) for v in values)\n')
PARSER_TEST = ('import os, sys\n'
               'sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))\n'
               'from kvparse import parse_lines\n'
               'assert parse_lines("home = http://x.org/?a=1\\n")["home"] == "http://x.org/?a=1"\n')
# a stand-in for `go test`: runs only files named *_test.EXT (any other: "no test files", exit 0)
GOTEST = ('import os, re, sys\npath = sys.argv[1]\nname = os.path.basename(path)\n'
          'if not re.fullmatch(r".+_test\\.[A-Za-z]+", name):\n'
          '    print("?   " + name + " [no test files]"); sys.exit(0)\n'
          'if b"BUG" in open(path, "rb").read():\n    print("--- FAIL: TestStore"); sys.exit(1)\n'
          'print("ok")\n')
STORE = ''.join(f'// line {i}\n' for i in range(12)) + '// BUG\n' + '// end\n'
# a build into out/ (as `javac -d out`), then a run of everything built there (as JUnit's
# --scan-classpath): an empty source builds nothing, and what an earlier run built fails still
BUILD = ('import os, sys\ndata = open(sys.argv[1], "rb").read()\n'
         'os.makedirs("out", exist_ok=True)\n'
         'if data.strip():\n    open(os.path.join("out", "Calc.class"), "wb").write(data)\n'
         'for name in sorted(os.listdir("out")):\n'
         '    if b"BUG" in open(os.path.join("out", name), "rb").read():\n'
         '        print("CalcTest: AssertionFailedError"); sys.exit(1)\n')


class InPlaceOptInTest(CliTest):
    """Candidates go in the input's place only with --in-place; a command that never
    sees the input is said, not shrunk to nothing."""
    def setUp(self):
        super().setUp()
        isolated(self)

    run_here = PlacesTest.run_here

    def own_name_project(self):
        self.write('job.py', OWN)
        self.write('helpers.py', HELPERS)
        return snapshot(self.dir)

    def test_without_in_place_whittle_stops_before_writing_in_the_input_s_place(self):
        before = self.own_name_project()
        code, out = self.run_here('shrink', 'job.py', '--', PY, '{}')
        self.assertEqual(code, 2, out)
        self.assertIn('run again with --in-place', out)
        self.assertIn('job.py.whittle-backup', out)
        self.assertNotIn('target: ', out.split('copied alone')[-1])  # no search after
        self.assertEqual(snapshot(self.dir), before)  # nothing made, nothing changed
        # the copy's line names what it printed that the original never did
        self.assertIn('ValueError', out.split('copied alone')[1])
        self.assertIn('but it prints a line the original never did', out)
        self.assertIn('note: no helpers.py beside, using int', out)

    def test_with_in_place_candidates_go_in_the_input_s_place_and_it_comes_back(self):
        before = self.own_name_project()
        code, out = self.run_here('shrink', 'job.py', '--in-place', '--', PY, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle writes each candidate in its place (--in-place)', out)
        self.assertIn('verified: fails as the target', out)
        self.assertEqual(snapshot(self.dir, leave_out={'job.whittled.py'}), before)
        self.assertIn(b'parse("x")', read(os.path.join(self.dir, 'job.whittled.py')))
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'job.py' + places.BACKUP)))

    def test_without_in_place_a_diff_of_two_files_stops_before_writing_in_bad_s_place(self):
        self.write('helpers.py', HELPERS)
        self.write('good.py', 'import helpers\nfor r in ["1", "2", "3"]:\n    helpers.parse(r)\n')
        self.write('bad.py', 'import helpers\nfor r in ["1", "x", "3"]:\n    helpers.parse(r)\n')
        before = snapshot(self.dir)
        code, out = self.run_here('diff', 'good.py', 'bad.py', '--', PY, '{}')
        self.assertEqual(code, 2, out)
        self.assertIn('run again with --in-place', out)
        self.assertIn('bad.py.whittle-backup', out)
        self.assertEqual(snapshot(self.dir), before)

    def parser_project(self):
        self.write('src/kvparse.py', PARSER)
        self.write('tests/test_kvparse.py', PARSER_TEST)
        return snapshot(self.dir)

    def test_a_command_with_no_braces_that_never_reads_a_candidate_is_said_not_shrunk(self):
        before = self.parser_project()
        code, out = self.run_here('shrink', 'src/kvparse.py', '--', PY, 'tests/test_kvparse.py',
                                  env=dict(self.env, PYTHONDONTWRITEBYTECODE='1'))
        self.assertIn('target: exit 1: ValueError: too many values', out)  # the file's own bug
        self.assertEqual(code, 1, out)
        # the check of the empty answer on disk finds the program reads the file by its name
        self.assertIn('NOT verified: no `{}` in the command', out)
        self.assertIn('the command reads kvparse.py from disk instead of stdin', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertEqual(snapshot(self.dir), before)  # no empty answer saved

    def test_with_in_place_a_command_with_no_braces_shrinks_the_file_it_reads_by_name(self):
        before = self.parser_project()
        code, out = self.run_here('shrink', 'src/kvparse.py', '--in-place', '--', PY,
                                  'tests/test_kvparse.py',
                                  env=dict(self.env, PYTHONDONTWRITEBYTECODE='1'))
        self.assertIn('target: exit 1: ValueError: too many values', out)  # the file's own bug
        self.assertEqual(code, 0, out)
        self.assertNotIn('copied alone', out)  # straight to its place
        self.assertIn('the command has no `{}` and the program finds kvparse.py by its name, so '
                      'whittle writes each candidate in its place (--in-place)', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        answer = read(os.path.join(self.dir, 'src', 'kvparse.whittled.py'))
        self.assertTrue(0 < len(answer) < len(PARSER), answer)
        self.assertIn(b'split("=")', answer)
        self.assertEqual(snapshot(self.dir, leave_out={'src/kvparse.whittled.py'}), before)

    def test_a_command_with_braces_whose_empty_input_fails_the_same_way_is_told_so(self):
        self.write('fail.py', 'raise ValueError("always")\n')
        self.write('in.txt', 'one\ntwo\n')
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'fail.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('-> 0 bytes', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn('an empty input fails the same way, so this failure does not depend on the '
                      'input', out)

    # a build into out/ and a test scan of it (javac and JUnit): an empty answer must not be called
    # verified only by what an earlier run built
    def test_an_empty_answer_that_fails_only_beside_what_runs_left_is_not_verified(self):
        self.write('build.py', BUILD)
        self.write('Calc.java', 'class Calc {\n  int f() { return 1; } // BUG\n}\n')
        code, out = self.run_here('shrink', 'Calc.java', '--', PY, 'build.py', '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('-> 0 bytes', out)
        self.assertIn('NOT verified: an empty input fails the same way, but only beside what '
                      f'earlier runs left in the folder (out{os.sep})', out)
        self.assertNotIn('does not depend on the input', out)

    # `go test` runs only *_test.go: the answer must not be saved under a name the tool never runs
    def test_a_test_file_s_answer_gets_a_name_its_tool_runs(self):
        self.write('gotest.py', GOTEST)
        self.write('store_test.go', STORE)
        code, out = self.run_here('shrink', 'store_test.go', '--', PY, 'gotest.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('saved to store_whittled_test.go', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertIn(b'BUG', read(os.path.join(self.dir, 'store_whittled_test.go')))
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'store_test.whittled')))

    def test_an_answer_its_tool_never_runs_under_its_name_is_not_called_flaky(self):
        self.write('gotest.py', GOTEST)
        self.write('store_test.go', STORE)
        # every other name the answer could take is in the way (the user's own files)
        for name in ('store_whittled_test.go', 'stowd_test.go'):
            os.makedirs(os.path.join(self.dir, name))
        self.write('store_test.whittled', 'mine\n')
        self.write('store_test.whittled.d', 'mine too\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'store_test.go', '--', PY, 'gotest.py', '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('the tool may not run a file of the name it is saved under', out)
        self.assertNotIn('so the failure is flaky', out)
        # the answer, not verified, takes its own name; the user's files are as they were
        self.assertIn('saved to store_test.unverified.go', out)
        after = snapshot(self.dir)
        with open(os.path.join(self.dir, 'store_test.unverified.go'), 'rb') as f:
            self.assertEqual(f.read().strip(), b'BUG', out)
        del after['store_test.unverified.go']
        self.assertEqual(after, before)


# a stand-in for pytest: keeps its cache folder (and bytecode) beside the start folder as pytest does,
# then fails on BUG
CACHING = ('import os, sys\nfor folder in (".pytest_cache", "__pycache__"):\n'
           '    os.makedirs(os.path.join(folder, "v"), exist_ok=True)\n'
           '    open(os.path.join(folder, "v", "lastfailed"), "w").write("{}")\n'
           'if b"BUG" in open(sys.argv[-1], "rb").read():\n    raise ValueError("bug")\n')
# a stand-in for a test runner that needs the conftest.py beside the test file, fails with one
# error, and cuts its summary line at 60 columns, as pytest cuts its "short test summary" to the
# terminal's width: a longer file name cuts that line elsewhere, the error stays the same
CUTS = ('import os, sys\np = sys.argv[1]\n'
        'if not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(p)), "conftest.py")):\n'
        '    print("ERROR: fixture limit not found"); sys.exit(4)\n'
        'if b"BUG" in open(p, "rb").read():\n'
        '    print(("summary " + os.path.basename(p) + " one failed, two passed, in a while, '
        'more text")[:60])\n'
        '    raise ValueError("the total is over the limit")\n')
# a stand-in for pytest that needs the conftest.py beside the test file, cannot import a module
# name with a dot in it, and first says which rows it collected (pytest: "collected 10 items"), so
# any shorter input prints a line the original never did, whatever its name
COLLECTS = ('import os, sys\np = sys.argv[1]\n'
            'here = os.path.dirname(os.path.abspath(p))\n'
            'if not os.path.exists(os.path.join(here, "conftest.py")):\n'
            '    print("ERROR: fixture limit not found"); sys.exit(4)\n'
            'if "." in os.path.basename(p)[:-3]:\n'
            '    print("ImportError: no module named", os.path.basename(p)[:-3]); sys.exit(2)\n'
            'text = open(p, "rb").read()\n'
            'print("collected rows", "".join(chr(97 + i) for i in range(text.count(b"# row"))))\n'
            'if b"BUG" in text:\n    raise ValueError("the total is over the limit")\n')
# the same that also cuts its summary line at 60 columns, as CUTS does
COLLECTS_AND_CUTS = COLLECTS.replace(
    '    raise', '    print(("summary " + os.path.basename(p) + " one failed, two passed, '
    'in a while, more text")[:60])\n    raise')
# a stand-in for jest: runs only files named *.test.js or *.spec.js (others: "No tests found")
JEST = ('import re, sys\np = sys.argv[1]\n'
        'if not re.search(r"\\.(test|spec)\\.js$", p):\n'
        '    print("No tests found, exiting with code 1"); sys.exit(1)\n'
        'if b"BUG" in open(p, "rb").read():\n    print("expect(received).toBe(expected)"); sys.exit(1)\n')


class ToolNamesTest(CliTest):
    """What test tools keep or look for: their cache folders, the width they cut lines to, the
    names they run."""

    def setUp(self):
        super().setUp()
        isolated(self)

    run_here = PlacesTest.run_here

    def test_a_tools_own_cache_folders_leave_the_runs_side_by_side(self):
        self.write('runner.py', CACHING)
        self.write('in.txt', ''.join(f'line {i}\n' for i in range(20)) + 'BUG\n')
        code, out = self.run_here('shrink', 'in.txt', '-j', '4', '--', PY, 'runner.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('one at a time', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)

    def test_pytests_cache_still_counts_when_the_command_reads_it(self):
        self.write('runner.py', CACHING)
        self.write('in.txt', ''.join(f'line {i}\n' for i in range(6)) + 'BUG\n')
        code, out = self.run_here('shrink', 'in.txt', '-j', '4', '--', PY, 'runner.py', '--lf',
                                  '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('the command writes into the folder it runs in (.pytest_cache)', out)

    def test_an_answer_name_that_cuts_the_summary_elsewhere_gets_one_as_long_as_the_input(self):
        self.write('conftest.py', 'LIMIT = 3\n')
        self.write('runner.py', CUTS)
        self.write('test_orders.py', ''.join(f'# row {i}\n' for i in range(12)) + '# BUG\n')
        code, out = self.run_here('shrink', 'test_orders.py', '--', PY, 'runner.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('saved to test_ordewd.py', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)

    def test_an_answer_printing_a_new_line_under_any_name_gets_a_name_the_tool_imports(self):
        self.write('conftest.py', 'LIMIT = 3\n')
        self.write('runner.py', COLLECTS)
        self.write('test_orders.py', ''.join(f'# row {i}\n' for i in range(6)) + '# BUG\n')
        # --match: a search that compares whole errors only, as pytest's ended up doing when the
        # answer's assert said other numbers than the original's
        code, out = self.run_here('shrink', 'test_orders.py', '--match', 'over the limit', '--',
                                  PY, 'runner.py', '{}')
        self.assertIn('saved to test_orders_whittled.py', out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(code, 0, out)

    def test_an_answer_checked_twice_under_new_names_leaves_none_of_them_behind(self):
        self.write('conftest.py', 'LIMIT = 3\n')
        self.write('runner.py', COLLECTS_AND_CUTS)
        self.write('test_orders.py', ''.join(f'# row {i}\n' for i in range(6)) + '# BUG\n')
        code, out = self.run_here('shrink', 'test_orders.py', '--', PY, 'runner.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('saved to test_ordewd.py', out)
        self.assertEqual(sorted(os.listdir(self.dir)),
                         ['conftest.py', 'runner.py', 'test_orders.py', 'test_ordewd.py'], out)

    def test_a_jest_test_files_answer_keeps_the_ending_jest_looks_for(self):
        self.write('jest.py', JEST)
        self.write('calc.test.js', ''.join(f'// line {i}\n' for i in range(12)) + '// BUG\n')
        code, out = self.run_here('shrink', 'calc.test.js', '--', PY, 'jest.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('saved to calc_whittled.test.js', out)
        self.assertRegex(out, r'\nverified[^\n]*: fails as the target in 3/3 runs')
        self.assertIn(b'BUG', read(os.path.join(self.dir, 'calc_whittled.test.js')))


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
