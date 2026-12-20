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


class Project(CliTest):
    """test_places' helpers, without its tests (a subclass of PlacesTest would run them again)."""
    def setUp(self):
        super().setUp()
        test_places.private_temp(self)

    run_here = test_places.PlacesTest.run_here
    slow_project = test_places.PlacesTest.slow_project
    wait_for = test_places.PlacesTest.wait_for


class FolderTest(Project):
    def counter(self):
        """A file outside the project the command counts its runs in (not watched)."""
        folder = tempfile.mkdtemp(prefix='whittle-count-')
        self.addCleanup(remove, folder)
        return os.path.join(folder, 'count')

    def start(self, *args, env=None):
        log = open(os.path.join(tempfile.mkdtemp(prefix='whittle-log-'), 'log'), 'w+b')
        self.addCleanup(lambda: remove(os.path.dirname(log.name)))
        self.addCleanup(log.close)
        proc = subprocess.Popen([PY, WHITTLE, *args], cwd=self.dir, stdout=log,
                                stderr=subprocess.STDOUT, env=env)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        return proc, log

    def finish(self, proc, log):
        proc.wait(600)
        log.seek(0)
        return log.read().decode('utf-8', 'replace').replace('\r\n', '\n')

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
                               env=dict(os.environ, WT_COUNTER=counter))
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
        self.assertIn('your command made: counter.txt; left as its runs left them', out)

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
        self.assertIn('your command made: summary.txt', out)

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
                               env=dict(os.environ, WT_COUNTER=counter))
        self.wait_runs(counter, proc, 10)
        path = os.path.join(self.dir, 'settings.ini')
        mine = read(path) + b'user_added=1\n'
        self.write('settings.ini', mine)
        made_at = os.path.getsize(counter)
        out = self.finish(proc, log)
        self.assertGreater(os.path.getsize(counter), made_at, 'no run after the edit: ' + out)
        self.assertEqual(read(path), mine, out)
        self.assertIn('settings.ini', out)  # named: changed since a run last wrote it, left

    # R2's other half: a file that was there before, rewritten by the runs and not touched since,
    # goes back to its bytes from before whittle; what the command made stays
    def test_a_file_the_runs_rewrote_goes_back_and_what_they_made_stays(self):
        self.write('prog.py', PROG)
        self.write('data.txt', INPUT)
        self.write('settings.ini', '[main]\ncolor=blue\n')
        before = snapshot(self.dir)
        code, out = self.run_here('shrink', 'data.txt', '--', PY, 'prog.py', '{}')
        self.assertEqual(code, 0, out)
        after = snapshot(self.dir, {'data.whittled.txt', 'summary.txt'})
        self.assertEqual(after, before, out)  # settings.ini put back
        made = read(os.path.join(self.dir, 'summary.txt')).replace(b'\r\n', b'\n')
        self.assertEqual(made, b'made by prog\n')
        self.assertIn('your command made: summary.txt; left as its runs left them', out)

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
                                  env=dict(os.environ, PYTHONUNBUFFERED='1'),  # each line as said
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
                    f'@"{PY}" "{WHITTLE}" shrink job.py -- "{PY}" {{}} > "{log}" 2>&1\r\n')
        console = subprocess.Popen(['conhost.exe', 'cmd.exe', '/c', script])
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
            subprocess.run(['taskkill', '/F', '/PID', str(session_pid(backup))],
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
        self.assertEqual(places.recover(), [], 'nothing left for the next start')

    def test_a_killed_console_leaves_the_backup_for_the_next_start(self):
        before, backup, said = self.in_console('kill')
        self.assertTrue(os.path.exists(backup), said)  # the known-bad: no code ran
        code, out = self.run_here('check', '--runs', '1', '--', PY, '-c', 'pass')  # any next start
        self.assertIn('job.py holding a candidate: it is back as it was', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before, out)


class KilledTest(Project):
    # CI (lead): a whittle's start removed the siblings a whittle killed by `timeout` had left in
    # another project: it must remove only what still holds what that whittle wrote
    def test_a_copy_left_by_a_killed_whittle_and_edited_since_is_kept_and_named(self):
        before = self.slow_project(own_name=False)
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '-j', '2', '--', PY, '{}'],
                                cwd=self.dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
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
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', 'job.py', '--', PY, '{}'], cwd=self.dir,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.wait_for(proc, 'job.py' + places.BACKUP)
        proc.send_signal(signal.SIGHUP)
        out = proc.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertEqual(proc.returncode, 128 + signal.SIGHUP, out)
        self.assertNotIn('Traceback', out)
        self.assertEqual(snapshot(self.dir, {'job.unverified.py'}), before)


def session_pid(backup):
    """The process id of the whittle whose session names `backup`."""
    for name in os.listdir(places.SESSIONS):
        try:
            with open(os.path.join(places.SESSIONS, name), 'rb') as f:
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
