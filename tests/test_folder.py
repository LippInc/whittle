"""The user's folder while whittle runs the command where the input lives: no reset between runs
(each run sees what the runs before it left, as the user's own repeated runs do), and whittle
removes or rewrites only what it can prove it wrote itself (its candidates, its backup, its answer,
the bytecode Python writes for its candidates' names). What the command made stays and is named;
a file that was there before and that the runs rewrote goes back to its bytes from before whittle
only while it is as the run that last wrote it left it. In-place candidates survive the console
window being closed (Windows) and SIGHUP (POSIX).

Each test builds a small project in its own temp folder and runs whittle there, as a user would."""
import ctypes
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
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import test_places  # noqa: E402
from test_cli import PY, WHITTLE, CliTest, fixture, read, remove  # noqa: E402
from test_places import HELPERS, snapshot  # noqa: E402
from whittlelib import places  # noqa: E402

DATA = 'name=apple\nqty=3\nprice=1.20\nname=pear\nqty=x\nprice=0.80\nname=fig\nqty=7\nprice=2.00\n'
# fails with FileExistsError when out.lock, left by an earlier run, is there
LOCK = ('import os, sys\nif os.path.exists("out.lock"):\n'
        '    raise FileExistsError("out.lock already exists: another run is going")\n'
        'open("out.lock", "w").write(str(os.getpid()))\n'
        'for line in open(sys.argv[1]).read().splitlines():\n'
        '    if line.startswith("qty="):\n        int(line[4:])\nprint("ok")\n')
# keeps the last input it read in cache.txt: a later run with the same input passes
CACHE = ('import os, sys\ndata = open(sys.argv[1]).read()\nif os.path.exists("cache.txt"):\n'
         '    if open("cache.txt").read() == data:\n'
         '        print("cached: ok")\n        sys.exit(0)\n'
         '    raise RuntimeError("stale cache: input changed since last run")\n'
         'open("cache.txt", "w").write(data)\nfor line in data.splitlines():\n'
         '    if line.startswith("qty="):\n        int(line[4:])\nprint("ok")\n')
# writes summary.txt (and appends to settings.ini) only while the input holds `summary=yes`, so
# the original's runs write into the folder and candidates soon stop; counts its runs in a file
# outside the project (WT_COUNTER)
PROG = ('import os, sys, time\nctr = os.environ.get("WT_COUNTER")\nif ctr:\n'
        '    with open(ctr, "a") as f:\n        f.write("x")\ntime.sleep(0.08)\n'
        'data = open(sys.argv[1]).read()\nif "summary=yes" in data:\n'
        '    open("summary.txt", "w").write("made by prog\\n")\n'
        '    if os.path.exists("settings.ini"):\n'
        '        with open("settings.ini", "a") as f:\n            f.write("last_run=prog\\n")\n'
        'for line in data.splitlines():\n    if line.startswith("qty="):\n        int(line[4:])\n'
        'print("ok")\n')
INPUT = 'summary=yes\n' + ''.join(f'name=item{i}\nqty={i}\nprice={i}.00\n' for i in range(12)) \
    + 'name=pear\nqty=x\nprice=0.80\n' + ''.join(f'note{i}=filler\n' for i in range(8))
# runs the input as a module from its own file, writing bytecode beside it as Python does when
# nothing stops it (`__pycache__/STEM.cpython-3XX.pyc`)
# imports what is beside the file it runs, and only that (sys.path[0], its own folder, replaced): a copy run alone
# fails otherwise (no helpers.py beside it), so candidates run beside the original. With the folder kept, the copy
# found helpers.py too and failed as the original; only its folder in the traceback read otherwise (alike fix)
IMPORTER = ('import importlib.util, os, sys\nsys.dont_write_bytecode = False\n'
            'path = os.path.abspath(sys.argv[1])\nsys.path[0] = os.path.dirname(path)\n'
            'spec = importlib.util.spec_from_file_location("m", path)\n'
            'spec.loader.exec_module(importlib.util.module_from_spec(spec))\n')
JOB = ('import helpers\n' + ''.join(f'v{i} = helpers.parse("{i}")\n' for i in range(6))
       + 'helpers.parse("x")\n')
# a stand-in for pyflakes (not installed everywhere): PATH:LINE:COL: undefined name 'logger'
FLAKES = ('import sys\npath = sys.argv[1]\nbad = False\n'
          'for n, line in enumerate(open(path).read().splitlines(), 1):\n'
          '    col = line.find("logger")\n    if col >= 0:\n'
          '        print(f"{path}:{n}:{col + 1}: undefined name \'logger\'")\n        bad = True\n'
          'sys.exit(1 if bad else 0)\n')
APP = ('import os\n\n\ndef run(x):\n    y = x + 1\n    logger.info(y)\n    return y\n\n\n'
       'def other():\n    return os.getcwd()\n')


# needs a neighbour `marker` and its own name (WANT, default data.txt), so copies and siblings fail
# otherwise and candidates run in the input's place; sleeps SLOW s; ValueError when it holds BUG
CHK = ('import os, sys, time\np = sys.argv[1]\nd = os.path.dirname(os.path.abspath(p))\n'
       'if not os.path.exists(os.path.join(d, "marker")):\n    print("no marker"); sys.exit(3)\n'
       'if os.path.basename(p) != os.environ.get("WANT", "data.txt"):\n'
       '    print("wrong name"); sys.exit(2)\ndata = open(p, "rb").read()\n'
       'time.sleep(float(os.environ.get("SLOW", "0")))\n'
       'if b"BUG" in data:\n    raise ValueError("bug here")\n')
# counts its runs in WT_COUNTER (outside the project) as it starts, sleeps SLOW s (default 2),
# then exits 1 when the input holds BUG
SLOW = ('import os, sys, time\nctr = os.environ.get("WT_COUNTER")\nif ctr:\n'
        '    with open(ctr, "a") as f:\n        f.write("x")\n'
        'time.sleep(float(os.environ.get("SLOW", "2")))\n'
        'sys.exit(1 if b"BUG" in open(sys.argv[1], "rb").read() else 0)\n')
# a test runner of its own: imports the file by its module name beside a neighbour it needs (as
# pytest with a conftest.py), runs its test_ functions
RUNNER = ('import importlib, os, sys\npath = os.path.abspath(sys.argv[1])\n'
          'sys.path.insert(0, os.path.dirname(path))\nimport helper\n'
          'mod = importlib.import_module(os.path.splitext(os.path.basename(path))[0])\n'
          'for name in sorted(dir(mod)):\n    if name.startswith("test_"):\n'
          '        getattr(mod, name)()\nprint("all passed")\n')


class Project(CliTest):
    """test_places' helpers, without its tests (a subclass of PlacesTest would run them again)."""
    def setUp(self):
        super().setUp()
        test_places.isolated(self)

    run_here = test_places.PlacesTest.run_here
    slow_project = test_places.PlacesTest.slow_project
    wait_for = test_places.PlacesTest.wait_for

    def start(self, *args, env=None):
        log = open(os.path.join(tempfile.mkdtemp(prefix='whittle-log-'), 'log'), 'w+b')
        self.addCleanup(lambda: remove(os.path.dirname(log.name)))
        self.addCleanup(log.close)
        proc = subprocess.Popen([PY, WHITTLE, *args], cwd=self.dir, stdout=log,
                                stderr=subprocess.STDOUT, env=env or self.env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc, log

    def finish(self, proc, log):
        proc.wait(600)
        log.seek(0)
        return log.read().decode('utf-8', 'replace').replace('\r\n', '\n')


class FolderTest(Project):
    def counter(self):
        """A file outside the project the command counts its runs in (not watched)."""
        folder = tempfile.mkdtemp(prefix='whittle-count-')
        self.addCleanup(remove, folder)
        return os.path.join(folder, 'count')

    def wait_runs(self, counter, proc, n):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and proc.poll() is None:
            if os.path.exists(counter) and os.path.getsize(counter) >= n:
                return
            time.sleep(0.05)
        self.fail(f'the search never got to run {n}')

    def made_later(self, files, before=None):
        """whittle on PROG; once the search is under way (run 10), the user writes `files`; they
        must be there afterwards, byte for byte, with runs made after they appeared."""
        self.write('prog.py', PROG)
        self.write('data.txt', INPUT)
        for name, data in (before or {}).items():
            self.write(name, data)
        counter = self.counter()
        proc, log = self.start('shrink', 'data.txt', '--max-runs', '400', '--', PY, 'prog.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter))
        self.wait_runs(counter, proc, 10)
        for name, data in files.items():
            self.write(name, data)
        made_at = os.path.getsize(counter)
        out = self.finish(proc, log)
        self.assertGreater(os.path.getsize(counter), made_at, 'no run after the user wrote: ' + out)
        lost = {}
        for name, data in files.items():
            path = os.path.join(self.dir, name)
            if not os.path.exists(path) or read(path) != data:
                lost[name] = read(path) if os.path.exists(path) else 'gone'
        self.assertEqual(lost, {}, out)
        return out

    # (a) the README's flaky demo: whittle reset the counter before each run and said "passes"
    def test_a_counter_a_run_leaves_is_seen_by_the_next_so_the_demo_ends_in_more_than_one_way(self):
        shutil.copy(fixture('prices.json'), self.dir)
        shutil.copy(fixture('flaky.py'), self.dir)
        code, out = self.run_here('shrink', 'prices.json', '--', PY, 'flaky.py', 'counter.txt')
        self.assertEqual(code, 3, out)
        self.assertIn('prices.json ends in more than one way', out)
        self.assertNotIn('passes in all 3 runs', out)
        # as after 3 runs of yours
        self.assertEqual(read(os.path.join(self.dir, 'counter.txt')), b'3', out)
        self.assertIn('counter.txt changed while whittle ran', out)

    # (b1) a lock file the first run leaves makes the user's second run fail otherwise
    def test_a_lock_file_a_run_leaves_is_seen_by_the_next_and_never_verified_away(self):
        self.write('lock.py', LOCK)
        self.write('data.txt', DATA)
        code, out = self.run_here('shrink', 'data.txt', '--max-runs', '300', '--', PY, 'lock.py',
                                  '{}')
        self.assertEqual(code, 3, out)
        self.assertIn('data.txt ends in more than one way', out)
        self.assertIn('FileExistsError', out)
        self.assertNotIn('verified', out)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'out.lock')), out)

    # (b2) a cache the first run leaves makes the user's second run pass
    def test_a_cache_a_run_leaves_is_seen_by_the_next_and_never_verified_away(self):
        self.write('cache.py', CACHE)
        self.write('data.txt', DATA)
        code, out = self.run_here('shrink', 'data.txt', '--max-runs', '300', '--', PY, 'cache.py',
                                  '{}')
        self.assertEqual(code, 3, out)
        self.assertIn('data.txt ends in more than one way', out)
        self.assertIn('| pass', out)
        self.assertNotIn('verified', out)
        cached = read(os.path.join(self.dir, 'cache.txt')).decode().replace('\r\n', '\n')
        self.assertEqual(cached, DATA)  # as the last run left it (text mode: CRLF on Windows)

    # (c) 1: a user's file made mid-run, with the name of one the first run made
    def test_a_file_you_make_while_whittle_runs_is_kept_though_a_run_made_one_of_that_name(self):
        out = self.made_later({'summary.txt': b"MY OWN NOTES, not the program's\n"})
        self.assertIn('summary.txt changed while whittle ran', out)

    # (c) 2: user files made mid-run whose names start with the answer's name
    def test_a_file_you_make_while_whittle_runs_named_like_its_answer_is_kept(self):
        self.made_later({'data.whittled.txt.bak': b'my backup\n',
                         'data.whittled-notes.txt': b'my notes\n'})

    # (c) 3: a file that was there before, rewritten by the original's runs, then edited by the user
    def test_your_edit_to_a_file_the_runs_rewrote_is_kept(self):
        self.write('prog.py', PROG)
        self.write('data.txt', INPUT)
        self.write('settings.ini', '[main]\ncolor=blue\n')
        counter = self.counter()
        proc, log = self.start('shrink', 'data.txt', '--max-runs', '400', '--', PY, 'prog.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter))
        self.wait_runs(counter, proc, 10)
        path = os.path.join(self.dir, 'settings.ini')
        mine = read(path) + b'user_added=1\n'
        self.write('settings.ini', mine)
        made_at = os.path.getsize(counter)
        out = self.finish(proc, log)
        self.assertGreater(os.path.getsize(counter), made_at, 'no run after the edit: ' + out)
        self.assertEqual(read(path), mine, out)
        self.assertIn('settings.ini', out)  # named: changed since a run last wrote it, left

    # whittle never writes back a file that was there before (other than its input); what the
    # runs rewrote or made stays as they left it, as after the user's own runs, and is named
    def test_a_file_the_runs_rewrote_or_made_is_left_as_they_left_it_and_named(self):
        self.write('prog.py', PROG)
        self.write('data.txt', INPUT)
        self.write('settings.ini', '[main]\ncolor=blue\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'data.txt', '--', PY, 'prog.py', '{}')
        self.assertEqual(code, 0, out)
        after = snapshot(self.dir, {'data.whittled.txt', 'summary.txt', 'settings.ini'})
        self.assertEqual(after, {k: v for k, v in before.items() if k != 'settings.ini'}, out)
        settings = read(os.path.join(self.dir, 'settings.ini')).replace(b'\r\n', b'\n')
        self.assertTrue(settings.startswith(b'[main]\ncolor=blue\nlast_run=prog\n'), settings)
        made = read(os.path.join(self.dir, 'summary.txt')).replace(b'\r\n', b'\n')
        self.assertEqual(made, b'made by prog\n')
        self.assertIn('2 files: settings.ini, summary.txt changed while whittle ran', out)

    # R2: the bytecode Python writes for whittle's candidates beside the input goes; the user's
    # stays as it was
    @unittest.skipIf(getattr(sys, 'pycache_prefix', None), 'this Python writes bytecode under its pycache_prefix '
                     "(Apple's /usr/bin/python3 does), never beside the input")
    def test_bytecode_written_for_whittles_candidates_goes_and_yours_stays(self):
        self.write('run.py', IMPORTER)
        self.write('job.py', JOB)
        self.write('helpers.py', HELPERS)
        subprocess.run([PY, 'run.py', 'helpers.py'], cwd=self.dir, check=True)  # the user's own
        before = snapshot(self.dir)
        self.assertTrue(any(name.startswith('__pycache__/helpers.') for name in before), before)
        code, out = self.run_here('shrink', 'job.py', '-j', '2', '--', PY, 'run.py', '{}')
        self.assertIn('beside it (jw1.py', out)
        after = snapshot(self.dir)
        theirs = [name for name in after if name.startswith('__pycache__/jw')]
        self.assertEqual(theirs, [], out)
        self.assertEqual({name: after.get(name) for name in before}, before, out)

    # CI (lead): `whittle ... > whittle.out` in the start folder was named as changed by the runs;
    # being a file there before, it could also be put back as it was: empty
    def test_whittles_own_output_redirected_into_the_folder_is_never_named_nor_put_back(self):
        self.write('prog.py', PROG)
        self.write('data.txt', INPUT)
        out_path = os.path.join(self.dir, 'whittle.out')
        with open(out_path, 'wb') as out:
            code = subprocess.run([PY, WHITTLE, 'shrink', 'data.txt', '--', PY, 'prog.py', '{}'],
                                  cwd=self.dir, stdout=out, stderr=subprocess.STDOUT,
                                  env=dict(self.env, PYTHONUNBUFFERED='1'),  # each line as said
                                  timeout=600).returncode
        said = read(out_path).decode('utf-8', 'replace')
        self.assertEqual(code, 0, said)
        self.assertIn('verified: fails as the target in 3/3 runs', said)
        self.assertNotIn('whittle.out', said)

    # CI (lead), d07: pyflakes run on a copy prints the copy's path where the original's run
    # printed `app.py`; that is the same failure, so the search must stay on copies
    def test_a_path_spelled_another_way_by_a_copy_is_no_reason_to_run_beside_the_input(self):
        self.write('flakes.py', FLAKES)
        self.write('app.py', APP)
        code, out = self.run_here('shrink', 'app.py', '--', PY, 'flakes.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertIn("target: exit 1: app.py:N:N: undefined name 'logger'", out)
        self.assertNotIn('fails otherwise', out)
        self.assertNotIn('beside it', out)


class UserFilesTest(Project):
    """Your files while whittle runs where the input lives: your edits are kept, another whittle's
    candidates are never written back, killed sessions are put back at the next start."""

    def lines(self, n, bug_at):
        return ''.join(f'row {i} of the data file{" BUG" if i == bug_at else ""}\n'
                       for i in range(n))

    def wait_until(self, proc, done, seconds=60):
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        self.assertTrue(done(), 'never happened')

    # a save while the first run goes must not be taken for the command's and written back over
    def test_your_edit_saved_while_the_first_run_goes_is_kept(self):
        self.write('slow.py', SLOW)
        self.write('a.txt', self.lines(6, 3))
        self.write('notes.txt', 'my notes v1\n')
        counter = os.path.join(self.temp, 'count')  # outside the project: not watched
        proc, log = self.start('shrink', 'a.txt', '--', PY, 'slow.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter))
        self.wait_until(proc, lambda: os.path.exists(counter))  # the first run has begun
        time.sleep(0.5)  # it sleeps 2 s
        self.write('notes.txt', 'my notes v2 - important edit\n')
        self.assertEqual(os.path.getsize(counter), 1, 'the edit came after the first run')
        out = self.finish(proc, log)
        self.assertEqual(read(os.path.join(self.dir, 'notes.txt')),
                         b'my notes v2 - important edit\n', out)
        self.assertIn('notes.txt changed while whittle ran', out)

    # another whittle's candidate, seen at this whittle's start, must not be written back over the
    # original that other whittle has put back
    def test_another_whittles_candidates_are_never_written_back(self):
        self.write('chk.py', CHK)
        self.write('slow.py', SLOW)
        self.write('marker', '')
        self.write('a.txt', self.lines(8, 5))
        original = self.lines(30, 17).encode()
        self.write('b.txt', original)
        other, other_log = self.start('shrink', 'b.txt', '--in-place', '--', PY, 'chk.py', '{}',
                                      env=dict(self.env, WANT='b.txt', SLOW='0.4'))
        backup = os.path.join(self.dir, 'b.txt.whittle-backup')
        self.wait_until(other, lambda: os.path.exists(backup))
        time.sleep(1)
        this = self.run_here('shrink', 'a.txt', '--', PY, 'slow.py', '{}')[1]
        theirs = self.finish(other, other_log)
        self.assertEqual(read(os.path.join(self.dir, 'b.txt')), original, this + theirs)
        self.assertFalse(os.path.exists(backup))

    # in place mode, a save to the input must not be overwritten by the next candidate or the end
    def test_your_edit_to_the_input_while_candidates_run_in_its_place_is_kept(self):
        self.write('chk.py', CHK)
        self.write('marker', '')
        original = self.lines(40, 21).encode()
        self.write('data.txt', original)
        proc, log = self.start('shrink', 'data.txt', '--in-place', '--', PY, 'chk.py', '{}',
                               env=dict(self.env, SLOW='0.3'))
        backup = os.path.join(self.dir, 'data.txt.whittle-backup')
        self.wait_until(proc, lambda: os.path.exists(backup))
        time.sleep(1.5)
        self.write('data.txt', 'USER FIX: line two fixed\n')
        out = self.finish(proc, log)
        self.assertEqual(proc.returncode, 3, out)
        self.assertEqual(read(os.path.join(self.dir, 'data.txt')), b'USER FIX: line two fixed\n',
                         out)
        self.assertEqual(read(backup), original, out)
        self.assertIn('data.txt changed while whittle ran', out)

    def dead_session(self, name, folder, held, original, written):
        """A session of a whittle killed with FILE holding `held` and its original in the backup."""
        path = os.path.join(folder, 'f.txt')
        with open(path, 'wb') as f:
            f.write(held)
        with open(path + '.whittle-backup', 'wb') as f:
            f.write(original)
        dead = subprocess.Popen([PY, '-c', 'pass'])
        dead.wait()
        os.makedirs(self.sessions, exist_ok=True)
        with open(os.path.join(self.sessions, name), 'w') as f:
            json.dump({'input': path, 'backup': path + '.whittle-backup',
                       'written': [hashlib.sha256(w).hexdigest() for w in written],
                       'pid': dead.pid}, f)
        return path

    # one killed session whittle cannot put back must not stop the others' recovery, and the
    # user's next whittle on that file is told what holds it
    def test_a_killed_session_that_cannot_be_put_back_is_said_and_the_others_recovered(self):
        held_folder = os.path.join(self.dir, 'held')
        other_folder = os.path.join(self.dir, 'other')
        os.makedirs(held_folder)
        os.makedirs(other_folder)
        held = self.dead_session('a.json', held_folder, b'my edit\n', b'ORIGINAL A\n',
                                 [b'cand'])
        other = self.dead_session('zzz.json', other_folder, b'cand', b'ORIGINAL B\n', [b'cand'])
        if os.name == 'nt':  # an editor holds it open: it cannot be moved aside
            holder = open(held, 'rb')
            self.addCleanup(holder.close)
        else:  # a folder whittle cannot rename in
            os.chmod(held_folder, 0o555)
            self.addCleanup(os.chmod, held_folder, 0o755)
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(other), b'ORIGINAL B\n', out)  # the other session: recovered
        self.assertIn('could not be put back', out)
        self.assertIn('f.txt.whittle-backup', out)
        code, out = self.run_here('shrink', held, '--', PY, '-c', 'pass')
        self.assertEqual(code, 4, out)
        self.assertNotIn('another whittle is running', out)
        self.assertIn('could not be put back', out)
        self.assertEqual(read(held), b'my edit\n')  # never written over

    # the lock on a dead session is held while its input is put back, so a second start
    # cannot recover it too
    def test_a_dead_session_stays_locked_while_it_is_recovered(self):
        self.dead_session('a.json', self.dir, b'cand', b'ORIGINAL\n', [b'cand'])
        seen = []
        restore = places.restore

        def checked(*args):
            with open(os.path.join(self.sessions, 'a.json'), 'r+b') as f:
                try:
                    places.lock(f)
                    seen.append('free')
                except OSError:
                    seen.append('locked')
            return restore(*args)
        sessions, places.SESSIONS, places.restore = places.SESSIONS, self.sessions, checked
        try:
            places.recover()
        finally:
            places.SESSIONS, places.restore = sessions, restore
        self.assertEqual(seen, ['locked'])
        self.assertEqual(read(os.path.join(self.dir, 'f.txt')), b'ORIGINAL\n')

    # the sessions folder goes, once empty, after a start recovers the last session
    def test_the_sessions_folder_goes_with_the_last_session_a_start_recovers(self):
        self.dead_session('a.json', self.dir, b'cand', b'ORIGINAL\n', [b'cand'])
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')
        self.assertIn('back as it was', out)
        self.assertFalse(os.path.exists(self.sessions), out)

    # whittle run again on a test file must not leave its answers under several names a test
    # runner collects
    def test_a_test_file_gets_one_answer_name_however_often_whittle_runs(self):
        self.write('runner.py', RUNNER)
        self.write('helper.py', 'LIMIT = 3\n')
        self.write('test_x.py', 'import helper\n\ndef test_a():\n    assert helper.LIMIT == 3\n\n'
                                'def test_b():\n    items = [1, 2, 3, 4]\n'
                                '    assert len(items) <= helper.LIMIT, "too many items"\n')
        before = set(snapshot(self.dir))
        outs = [self.run_here('shrink', 'test_x.py', '--', PY, 'runner.py', '{}')[1]
                for _ in range(2)]
        answers = sorted(name for name in snapshot(self.dir) if name not in before)
        self.assertEqual(answers, ['test_x_whittled.py'], outs)
        for out in outs:
            self.assertIn('verified: fails as the target', out)
            self.assertIn('named like a test file', out)

    # diff in place prints GOOD's outcome where its search runs it, not from GOOD's own path
    def test_diff_in_place_says_how_good_ends_where_its_search_runs_it(self):
        self.write('chk.py', CHK)
        self.write('marker', '')
        self.write('good.txt', 'one\ntwo\nthree\n')
        self.write('bad.txt', 'one\ntwo BUG\nthree\n')
        code, out = self.run_here('diff', 'good.txt', 'bad.txt', '--in-place', '--', PY, 'chk.py',
                                  '{}', env=dict(self.env, WANT='bad.txt'))
        self.assertEqual(code, 0, out)
        self.assertIn('so whittle writes each candidate in its place', out)
        self.assertIn('GOOD: pass', out)


# a command that changes what it reads: counts its runs in WT_COUNTER as it starts, reads the
# file, then deletes it (HOW=delete) or writes other bytes over it (HOW=rewrite), sleeps SLOW s,
# and fails when what it read holds BUG
CHANGES = ('import os, sys, time\nctr = os.environ.get("WT_COUNTER")\nif ctr:\n'
           '    with open(ctr, "a") as f:\n        f.write("x")\n'
           'p = sys.argv[1]\ndata = open(p, "rb").read()\n'
           'if os.environ.get("HOW") == "delete":\n    os.remove(p)\n'
           'else:\n    open(p, "wb").write(b"REWRITTEN BY THE COMMAND\\n")\n'
           'time.sleep(float(os.environ.get("SLOW", "0")))\n'
           'if b"BUG" in data:\n    raise ValueError("bug in what it read")\n')
# a formatter: strips trailing blanks from the file it is given, writes it back, then checks it
FORMATTER = ('import sys\np = sys.argv[1]\ndata = open(p).read()\n'
             'open(p, "w").write("\\n".join(l.rstrip() for l in data.splitlines()) + "\\n")\n'
             'if "BUG" in data:\n    raise ValueError("bug")\n')


class SelfChangingTest(Project):
    """A command that deletes or rewrites the file it reads: every run of the original sees the
    original bytes, the input holds them again at the end, and an edit of yours is never lost."""
    wait_until = UserFilesTest.wait_until

    def lines(self, n, bug_at, blank=''):
        return ''.join(f'row {i}{blank}{" BUG" if i == bug_at else ""}\n' for i in range(n))

    def shrinks_and_puts_back(self, script, how=''):
        self.write('cmd.py', script)
        original = self.lines(12, 7, blank='   ').encode()
        self.write('in.txt', original)
        stamp = os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'cmd.py', '{}',
                                  env=dict(self.env, HOW=how))
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertNotIn('more than one way', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        # back with its own time too, as a file whittle never touched keeps it
        self.assertEqual(os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns, stamp, out)
        self.assertEqual(snapshot(self.dir, {'in.whittled.txt'}), before, out)  # nothing else left
        self.assertIn(b'BUG', read(os.path.join(self.dir, 'in.whittled.txt')))
        return out

    def test_a_command_that_deletes_its_input_finds_the_bug_and_the_input_comes_back(self):
        out = self.shrinks_and_puts_back(CHANGES, 'delete')
        self.assertIn('in.txt changed while the command first ran (by the command itself, or by '
                      'you or another program)', out)

    def test_a_command_that_rewrites_its_input_finds_the_bug_and_the_input_comes_back(self):
        self.shrinks_and_puts_back(CHANGES, 'rewrite')

    def test_the_check_on_disk_of_a_command_that_rewrites_its_input_by_name_keeps_the_original(self):
        # no `{}`: candidates go on stdin, and the command also writes in.txt by its name each run;
        # at the end whittle puts the answer at in.txt to see whether the command reads it from
        # disk, and that run rewrites it too: neither an edit of yours nor a reason to keep the
        # original out of its place
        self.write('cmd.py', 'import sys\ndata = sys.stdin.buffer.read()\n'
                             'open("in.txt", "ab").write(b"run\\n")\n'
                             'if b"BUG" in data:\n    raise ValueError("bug in what it read")\n')
        original = self.lines(12, 7).encode()
        self.write('in.txt', original)
        stamp = os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'cmd.py')
        self.assertIn('in.txt changed while the command first ran', out)
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        self.assertEqual(os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns, stamp, out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-backup')), out)
        # what the check's run left at in.txt is kept beside it and named, never lost
        left = [name for name in os.listdir(self.dir) if name.startswith('in.txt.whittle-left')]
        self.assertTrue(left, out)
        for name in left:
            self.assertIn(name, out)

    def test_a_command_that_reads_and_rewrites_its_input_by_name_gets_it_back_after_the_check(self):
        # no `{}`, and the command reads in.txt by its name (never a candidate) and appends to it:
        # the check on disk puts the empty answer there, sees the failure change, puts the
        # original back and runs once more to confirm, a run that rewrites in.txt after whittle
        # put it back
        self.write('cmd.py', 'data = open("in.txt", "rb").read()\n'
                             'open("in.txt", "ab").write(b"run\\n")\n'
                             'if b"BUG" in data:\n    raise ValueError("bug in what it read")\n')
        original = self.lines(12, 7).encode()
        self.write('in.txt', original)
        stamp = os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'cmd.py')
        self.assertIn('the command reads in.txt from disk instead of stdin', out)
        self.assertEqual(code, 1, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        self.assertEqual(os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns, stamp, out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-backup')), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-original')), out)

    def test_a_formatter_finds_its_bug_and_the_input_comes_back_unformatted(self):
        self.shrinks_and_puts_back(FORMATTER)

    def test_a_diff_whose_command_deletes_what_it_reads_leaves_good_and_bad_as_they_were(self):
        self.write('cmd.py', CHANGES)
        self.write('good.txt', self.lines(5, -1))
        self.write('bad.txt', self.lines(5, 2))
        before = snapshot(self.dir)
        code, out = self.run_here('diff', 'good.txt', 'bad.txt', '--', PY, 'cmd.py', '{}',
                                  env=dict(self.env, HOW='delete'))
        self.assertEqual(code, 0, out)
        self.assertIn('so reverting just these ends this failure', out)
        self.assertEqual(snapshot(self.dir), before, out)

    def test_your_edit_while_a_command_that_rewrites_its_input_runs_is_never_lost(self):
        self.write('cmd.py', CHANGES)
        original = self.lines(6, 4).encode()
        self.write('in.txt', original)
        counter = os.path.join(self.temp, 'count')
        proc, log = self.start('shrink', 'in.txt', '--', PY, 'cmd.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter, SLOW='1.5'))
        self.wait_until(proc, lambda: os.path.exists(counter) and os.path.getsize(counter) >= 3)
        time.sleep(0.5)  # the third run has rewritten the file and sleeps
        mine = b'MY EDIT, row 4 BUG fixed\n'
        self.write('in.txt', mine)
        out = self.finish(proc, log)
        held = {name: read(os.path.join(self.dir, name)) for name in os.listdir(self.dir)
                if name.startswith('in.txt')}
        self.assertIn(mine, held.values(), out)  # kept: in the input, or beside it and named
        where = next(name for name, data in held.items() if data == mine)
        if where != 'in.txt':
            self.assertIn(where, out)
        self.assertIn(original, held.values(), out)  # and the original too
        where = next(name for name, data in held.items() if data == original)
        if where != 'in.txt':
            self.assertIn(where, out)

    def test_your_edit_during_the_second_run_of_a_command_that_rewrites_its_input_stays_in_it(self):
        # the first run rewrote in.txt; your edit lands during the second: the two runs left it
        # unlike each other, so whittle cannot tell whose is which and leaves it as it is
        self.write('cmd.py', CHANGES)
        original = self.lines(6, 4).encode()
        self.write('in.txt', original)
        counter = os.path.join(self.temp, 'count')
        proc, log = self.start('shrink', 'in.txt', '--', PY, 'cmd.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter, SLOW='1.5'))
        self.wait_until(proc, lambda: os.path.exists(counter) and os.path.getsize(counter) >= 2)
        time.sleep(0.5)  # the second run has rewritten the file and sleeps
        mine = b'MY EDIT, row 4 BUG fixed\n'
        self.write('in.txt', mine)
        out = self.finish(proc, log)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), mine, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt.whittle-backup')), original, out)
        self.assertIn('in.txt.whittle-backup', out)
        self.assertNotIn('verified: fails', out)

    def test_a_change_only_the_first_run_made_never_costs_the_original(self):
        # the command rewrites its input on its first run only (a fix-up that runs once): the
        # second run leaves it as whittle wrote it, so whittle takes that change for someone
        # else's and gives it back, but keeps the original to the end, beside the input
        marker, seen = os.path.join(self.temp, 'ran-once'), os.path.join(self.temp, 'seen')
        backup = os.path.join(self.dir, 'in.txt.whittle-backup')
        self.write('once.py', 'import os, sys\np = sys.argv[1]\ndata = open(p, "rb").read()\n'
                              f'open({seen!r}, "a").write("1" if os.path.exists({backup!r}) '
                              'else "0")\n'
                              f'if not os.path.exists({marker!r}):\n'
                              f'    open({marker!r}, "w").close()\n'
                              '    open(p, "wb").write(b"FORMATTED ONCE\\n")\n'
                              'if b"BUG" in data:\n    raise ValueError("bug")\n')
        original = self.lines(6, 4).encode()
        self.write('in.txt', original)
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'once.py', '{}')
        self.assertEqual(read(os.path.join(self.dir, 'in.txt.whittle-original')), original, out)
        self.assertIn('in.txt.whittle-original', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), b'FORMATTED ONCE\n', out)
        self.assertFalse(os.path.exists(backup), out)
        # every run after the first saw the original kept: a hard kill at any of them loses nothing
        runs = read(seen).decode()
        self.assertGreaterEqual(len(runs), 3, out)
        self.assertNotIn('0', runs[1:], out)

    def test_an_input_a_later_run_deleted_is_back_in_its_place_at_the_end(self):
        # the first run leaves in.txt alone, the second deletes it: nothing is there to keep, so
        # the original goes back where it was, not under another name
        count = os.path.join(self.temp, 'runs')
        self.write('later.py', 'import os, sys\np = sys.argv[1]\n'
                               f'c = {count!r}\n'
                               'n = len(open(c).read()) + 1 if os.path.exists(c) else 1\n'
                               'open(c, "a").write("x")\n'
                               'data = open(p, "rb").read()\n'
                               'if n == 2:\n    os.remove(p)\n'
                               'if b"BUG" in data:\n    raise ValueError("bug")\n')
        original = self.lines(6, 4).encode()
        self.write('in.txt', original)
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'later.py', '{}')
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-original')), out)

    def test_an_input_that_is_a_link_stays_a_link_and_its_file_gets_the_original_back(self):
        # a formatter run on in.txt, a link to real/data.txt: whittle renamed the link aside and left a plain file
        # in its place, and data.txt kept the formatter's output (diff goes through the same Original)
        os.mkdir(os.path.join(self.dir, 'real'))
        original = self.lines(6, 4).encode()
        self.write(os.path.join('real', 'data.txt'), original)
        try:
            os.symlink(os.path.join('real', 'data.txt'), os.path.join(self.dir, 'in.txt'))
        except (OSError, NotImplementedError):  # Windows without the right to make links
            self.skipTest('no symlinks here')
        self.write('cmd.py', CHANGES)
        code, out = self.run_here('shrink', 'in.txt', '--', PY, 'cmd.py', '{}')
        self.assertIn('verified: fails as the target', out)
        self.assertTrue(os.path.islink(os.path.join(self.dir, 'in.txt')), out)
        self.assertEqual(os.readlink(os.path.join(self.dir, 'in.txt')), os.path.join('real', 'data.txt'))
        self.assertEqual(read(os.path.join(self.dir, 'real', 'data.txt')), original, out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, 'real'))), ['data.txt'], out)

    def test_run_inside_the_temp_folder_whittles_own_sessions_are_not_the_commands(self):
        # run from the temp folder, where whittle keeps its sessions, with a command that rewrites its input (its
        # session stays open): whittle named its own whittle.sessions as written by the command, and ran it -j 1
        for name, text in (('cmd.py', CHANGES), ('in.txt', self.lines(6, 4))):
            with open(os.path.join(self.temp, name), 'w') as f:
                f.write(text)
        self.assertFalse(os.path.exists(self.sessions))
        done = subprocess.run([PY, WHITTLE, 'shrink', 'in.txt', '--', PY, 'cmd.py', '{}'], capture_output=True,
                              cwd=self.temp, timeout=600, env=self.env)
        out = (done.stdout + done.stderr).decode('utf-8', 'replace')
        self.assertIn('verified: fails as the target', out)
        self.assertNotIn('whittle.sessions', out)
        self.assertNotIn('writes into the folder it runs in', out)

    def test_run_inside_a_temp_folder_reached_through_a_link_whittles_own_sessions_are_not_the_commands(self):
        # macOS: the temp folder is /var/folders/..., and /var is a link to /private/var; the folder the command runs
        # in reads back as the real path, so whittle named its own whittle.sessions as the command's (CI, 0d182e8).
        # The input named by its path through the link, run there: the start folder (its real path) and the input's
        # folder (the link) are one folder, and whittle named its own backup and candidate as the command's writes.
        # Run from elsewhere: the folder is listed by the link's path, and its sessions folder is told by real path
        for n, (through_link, start_there) in enumerate(((False, True), (True, True), (True, False))):
            with self.subTest(input_named_through_the_link=through_link, run_in_that_folder=start_there):
                real, link = os.path.join(self.temp, f'real{n}'), os.path.join(self.temp, f'link{n}')
                os.mkdir(real)
                try:
                    os.symlink(real, link, target_is_directory=True)
                except (OSError, NotImplementedError):
                    self.skipTest('no folder links here')
                for name, text in (('cmd.py', CHANGES), ('in.txt', self.lines(6, 4))):
                    with open(os.path.join(real, name), 'w') as f:
                        f.write(text)
                env = dict(self.env, TEMP=link, TMP=link, TMPDIR=link)
                given = os.path.join(link, 'in.txt') if through_link else 'in.txt'
                done = subprocess.run([PY, WHITTLE, 'shrink', given, '--', PY, os.path.join(link, 'cmd.py'), '{}'],
                                      capture_output=True, cwd=link if start_there else self.dir, timeout=600, env=env)
                out = (done.stdout + done.stderr).decode('utf-8', 'replace')
                self.assertIn('verified: fails as the target', out)
                self.assertNotIn('whittle.sessions', out)
                self.assertNotIn('writes into the folder it runs in', out)

    def test_a_command_that_turns_its_input_into_a_folder_never_costs_the_original(self):
        # the first run deletes in.txt and makes a folder there: whittle stopped (exit 4), dropped its copy in temp,
        # then failed to read the folder at the end, so the original bytes were nowhere (shrink and diff alike)
        self.write('swap.py', 'import os, sys\np = sys.argv[1]\ndata = open(p, "rb").read()\n'
                              'if b"BUG" in data:\n    os.remove(p)\n    os.mkdir(p)\n    raise ValueError("bug")\n')
        original = self.lines(6, 4).encode()
        for mode, inputs in (('shrink', ['in.txt']), ('diff', ['good.txt', 'in.txt'])):
            with self.subTest(mode=mode):
                aside = os.path.join(self.dir, 'in.txt.whittle-original')
                if os.path.isdir(os.path.join(self.dir, 'in.txt')):  # the last subtest's
                    os.rmdir(os.path.join(self.dir, 'in.txt'))
                if os.path.exists(aside):
                    os.remove(aside)
                self.write('in.txt', original)
                self.write('good.txt', self.lines(6, -1))
                code, out = self.run_here(mode, *inputs, '--', PY, 'swap.py', '{}')
                self.assertEqual(code, 4, out)
                self.assertTrue(os.path.isdir(os.path.join(self.dir, 'in.txt')), out)  # as the command left it
                self.assertEqual(read(aside), original, out)
                self.assertIn('in.txt.whittle-original', out)
                self.assertNotIn('cannot keep its original bytes', out)

    def test_your_edit_during_the_first_run_of_a_command_that_leaves_its_input_is_kept(self):
        # whittle cannot tell at once whether the first run or you changed the input: the second
        # run, which leaves it, tells
        self.write('slow.py', SLOW)
        original = self.lines(6, 3).encode()
        self.write('in.txt', original)
        counter = os.path.join(self.temp, 'count')
        proc, log = self.start('shrink', 'in.txt', '--', PY, 'slow.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter, SLOW='1.5'))
        self.wait_until(proc, lambda: os.path.exists(counter))
        time.sleep(0.5)
        mine = original + b'my own last line\n'
        self.write('in.txt', mine)
        self.assertEqual(os.path.getsize(counter), 1, 'the edit came during the first run')
        out = self.finish(proc, log)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), mine, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt.whittle-original')), original, out)
        self.assertIn('in.txt.whittle-original', out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-backup')), out)

    def test_ctrl_c_during_the_first_run_keeps_your_edit_and_the_original_beside_it(self):
        # no backup exists yet then (the guard comes after the first run): whittle cannot tell
        # your change from the command's, so in.txt is left as it is and the original bytes go
        # beside it, and the line says so
        self.write('slow.py', SLOW)
        original = self.lines(6, 3).encode()
        self.write('in.txt', original)
        counter = os.path.join(self.temp, 'count')
        how = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' \
            else {'start_new_session': True}
        log = open(os.path.join(tempfile.mkdtemp(prefix='whittle-log-'), 'log'), 'w+b')
        self.addCleanup(lambda: remove(os.path.dirname(log.name)))
        self.addCleanup(log.close)
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'in.txt', '--', PY, 'slow.py', '{}'],
                                cwd=self.dir, stdout=log, stderr=subprocess.STDOUT,
                                env=dict(self.env, WT_COUNTER=counter, SLOW='3'), **how)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_until(proc, lambda: os.path.exists(counter))  # the first run has begun
        mine = original + b'my own last line\n'
        self.write('in.txt', mine)
        self.assertEqual(os.path.getsize(counter), 1, 'the edit came during the first run')
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGINT)
        out = self.finish(proc, log)
        self.assertIn(proc.returncode, (130, 128 + getattr(signal, 'SIGBREAK', 2)), out)
        self.assertNotIn('Traceback', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), mine, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt.whittle-original')), original, out)
        self.assertIn('in.txt.whittle-original', out)

    def test_a_hard_kill_while_the_command_rewrites_its_input_leaves_it_to_the_next_start(self):
        self.write('cmd.py', CHANGES)
        original = self.lines(10, 4).encode()
        self.write('in.txt', original)
        counter = os.path.join(self.temp, 'count')
        proc, log = self.start('shrink', 'in.txt', '--', PY, 'cmd.py', '{}',
                               env=dict(self.env, WT_COUNTER=counter, SLOW='1'))
        self.wait_until(proc, lambda: os.path.exists(counter) and os.path.getsize(counter) >= 3)
        time.sleep(0.3)  # the third run has rewritten the input and sleeps
        proc.kill()  # TerminateProcess on Windows, SIGKILL elsewhere: no clean-up runs
        self.finish(proc, log)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt.whittle-backup')), original)
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        self.assertIn('it is back as it was', out)
        self.assertNotIn('whittle-killed', out)  # what the run left there was the run's
        self.assertEqual(sorted(name for name in os.listdir(self.dir) if name.startswith('in')),
                         ['in.txt'], out)

    def test_a_hard_kill_during_the_first_run_of_a_command_that_rewrites_its_input_loses_nothing(
            self):
        # no backup exists yet then (whittle does not know yet that the command writes its input):
        # a copy in whittle's temp folder holds the input, and the next start puts it back
        for how in ('rewrite', 'delete'):
            with self.subTest(how=how):
                self.write('cmd.py', CHANGES)
                original = self.lines(10, 4).encode()
                self.write('in.txt', original)
                counter = os.path.join(self.temp, 'count-' + how)
                proc, log = self.start('shrink', 'in.txt', '--', PY, 'cmd.py', '{}',
                                       env=dict(self.env, WT_COUNTER=counter, SLOW='3', HOW=how))
                self.wait_until(proc, lambda: os.path.exists(counter))
                time.sleep(0.5)  # the first run has changed the input and sleeps
                proc.kill()  # TerminateProcess on Windows, SIGKILL elsewhere: no clean-up runs
                self.finish(proc, log)
                self.assertNotEqual(places.read_or_none(os.path.join(self.dir, 'in.txt')),
                                    original, 'the kill came after the first run changed it')
                code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')
                self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
                self.assertIn('it is back as it was', out)
                for name in os.listdir(self.dir):
                    if name.startswith('in.txt.whittle-killed'):  # the command's rewrite, named
                        self.assertIn(name, out)
                        os.remove(os.path.join(self.dir, name))
                sessions = os.path.join(self.temp, 'whittle.sessions')
                self.assertEqual(os.listdir(sessions) if os.path.isdir(sessions) else [], [], out)

    def test_one_run_of_a_command_that_rewrites_its_input_puts_it_back_and_blames_no_one(self):
        # with --runs 1 no second run of the original at in.txt comes: what the first run left is
        # kept beside it, the original goes back, and whittle does not call the change someone's
        self.write('fmt.py', FORMATTER)
        original = self.lines(8, 5, blank='   ').encode()
        self.write('in.txt', original)
        stamp = os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns
        code, out = self.run_here('shrink', '--runs', '1', 'in.txt', '--', PY, 'fmt.py', '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'in.txt')), original, out)
        self.assertEqual(os.stat(os.path.join(self.dir, 'in.txt')).st_mtime_ns, stamp, out)
        self.assertNotIn("was not the command's", out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-original')), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.txt.whittle-backup')), out)
        for name in os.listdir(self.dir):
            if name.startswith('in.txt.whittle-left'):
                self.assertIn(name, out)


@unittest.skipUnless(os.name == 'nt' and shutil.which('conhost.exe'), 'a Windows console window')
class ConsoleWindowTest(Project):
    """whittle in its own console window, candidates written in the original's place; the window
    is closed as a user closes it (WM_CLOSE: CTRL_CLOSE_EVENT), or the process tree is killed
    (taskkill /F, the known-bad: nothing can run then, the next start puts it back)."""

    def in_console(self, how):
        before = self.slow_project()
        title = 'whittle-test-' + uuid.uuid4().hex
        log = os.path.join(self.dir + '-log.txt')
        self.addCleanup(lambda: os.path.exists(log) and os.remove(log))
        script = self.dir + '.cmd'
        self.addCleanup(lambda: os.path.exists(script) and os.remove(script))
        with open(script, 'w') as f:
            f.write(f'@title {title}\r\n@cd /d "{self.dir}"\r\n'
                    f'@"{PY}" "{WHITTLE}" shrink job.py --in-place -- "{PY}" {{}} > "{log}" '
                    '2>&1\r\n')
        console = subprocess.Popen(['conhost.exe', 'cmd.exe', '/c', script], env=self.env)
        self.addCleanup(lambda: console.poll() is None and subprocess.run(
            ['taskkill', '/F', '/T', '/PID', str(console.pid)], capture_output=True))
        self.wait_for(console, 'job.py' + places.BACKUP)
        backup = os.path.join(self.dir, 'job.py' + places.BACKUP)
        self.assertNotEqual(hashlib.sha256(read(os.path.join(self.dir, 'job.py'))).hexdigest(),
                            before['job.py'], 'a candidate is in its place')
        if how == 'close':
            window = find_window(title)
            self.assertTrue(window, 'no console window titled ' + title)
            ctypes.windll.user32.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE
        else:  # whittle first: with the console gone first, whittle hears CTRL_CLOSE_EVENT
            subprocess.run(['taskkill', '/F', '/PID', str(session_pid(self.sessions, backup))],
                           capture_output=True)
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(console.pid)], capture_output=True)
        console.wait(60)
        time.sleep(2)  # what the window's processes may still do: nothing must change after
        said = read(log).decode('utf-8', 'replace') if os.path.exists(log) else ''
        return before, backup, said

    def test_closing_the_console_window_puts_the_original_back(self):
        before, backup, said = self.in_console('close')
        self.assertFalse(os.path.exists(backup), said)
        # by whittle's own handler, not by another whittle's start (which recovers dead sessions)
        self.assertIn('the console window closed: what whittle wrote in your folders is put back',
                      said)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before, said)
        self.assertFalse(os.path.exists(self.sessions), 'nothing left for the next start')

    def test_a_killed_console_leaves_the_backup_for_the_next_start(self):
        before, backup, said = self.in_console('kill')
        self.assertTrue(os.path.exists(backup), said)  # the known-bad: no code ran
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertIn('job.py holding a candidate or what its command wrote there: it is back as '
                      'it was', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before, out)


class KilledTest(Project):
    # CI (lead): a whittle's start removed the siblings a whittle killed by `timeout` had left in
    # another project: it must remove only what still holds what that whittle wrote
    def test_a_copy_left_by_a_killed_whittle_and_edited_since_is_kept_and_named(self):
        before = self.slow_project(own_name=False)
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '-j', '2', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=self.env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'jw2.py')
        proc.kill()
        proc.communicate(timeout=60)
        edited = os.path.join(self.dir, 'jw1.py')
        self.write('jw1.py', 'print("mine now")\n')
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertEqual(code, 0, out)
        self.assertEqual(read(edited), b'print("mine now")\n', out)
        self.assertIn('jw1.py beside its input; each holds something else now', out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'jw2.py')), out)  # unchanged: gone
        self.assertEqual(snapshot(self.dir, {'job.unverified.py', 'jw1.py'}), before)


@unittest.skipIf(os.name == 'nt', 'POSIX signals')
class HangupTest(Project):
    def test_a_hangup_puts_the_original_back(self):
        # a terminal closed: SIGHUP does what SIGTERM does
        before = self.slow_project()
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--in-place', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True, env=self.env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'job.py' + places.BACKUP)
        proc.send_signal(signal.SIGHUP)
        out = proc.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertEqual(proc.returncode, 128 + signal.SIGHUP, out)
        self.assertNotIn('Traceback', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)


def session_pid(sessions, backup):
    """The process id of the whittle whose session (in the folder `sessions`) names `backup`."""
    for name in os.listdir(sessions):
        try:
            with open(os.path.join(sessions, name), 'rb') as f:
                info = json.loads(f.read().decode() or '{}')
        except (OSError, ValueError):
            continue
        if os.path.normcase(info.get('backup') or '') == os.path.normcase(backup):
            return info['pid']
    raise AssertionError('no session names ' + backup)


def find_window(title):
    """The top-level window whose title holds `title`, or None."""
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        text = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, text, 512)
        if title in text.value:
            found.append(hwnd)
        return True
    for _ in range(50):
        user32.EnumWindows(each, 0)
        if found:
            return found[0]
        time.sleep(0.1)
    return None


if __name__ == '__main__':
    unittest.main()
