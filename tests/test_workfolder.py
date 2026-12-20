"""A hard kill (`taskkill /F`, `SIGKILL`) leaves whittle no time to remove its work folder, which holds copies of the
input (for diff, all of GOOD's tree). The next whittle removes it (workspace.sweep), and never a folder whose whittle
still runs, nor one it cannot tell is whittle's."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WHITTLE = os.path.join(ROOT, 'whittle.py')
PY = sys.executable
HANG = 'import sys, time\nif b"HANG" in open(sys.argv[1], "rb").read():\n    time.sleep(600)\nsys.exit(1)\n'


class WorkFolderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-test-')
        self.temp = os.path.join(self.dir, 'temp')  # a temp folder of its own: other whittles never touch it
        os.mkdir(self.temp)
        self.env = dict(os.environ, TMP=self.temp, TEMP=self.temp, TMPDIR=self.temp)
        self.prog = os.path.join(self.dir, 'hang.py')
        with open(self.prog, 'w') as f:
            f.write(HANG)
        self.input = os.path.join(self.dir, 'in.txt')
        with open(self.input, 'w') as f:
            f.write('a\nb\nHANG\nc\n')
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(30)
        if os.name != 'nt':  # a killed whittle's runs, in process groups of their own, outlive it here
            subprocess.run(['pkill', '-9', '-f', self.prog], capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)

    def work_folders(self):
        return sorted(name for name in os.listdir(self.temp) if name.startswith('whittle-'))

    def start_hanging_whittle(self):
        """A whittle whose runs hang (no --timeout: the first runs set none), and its work folder once it has one."""
        proc = subprocess.Popen([PY, WHITTLE, 'check', '--runs', '2', '--', PY, self.prog, self.input], env=self.env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.dir)
        self.procs.append(proc)
        before = set(self.work_folders())
        for _ in range(300):
            made = set(self.work_folders()) - before
            if made:
                time.sleep(0.5)  # its runs have started
                return proc, made.pop()
            time.sleep(0.1)
        self.fail('whittle made no work folder in 30 s')

    def run_whittle(self):
        done = subprocess.run([PY, WHITTLE, 'check', '--runs', '1', '--', PY, '-c', 'pass'], env=self.env,
                              capture_output=True, text=True, cwd=self.dir, timeout=120)
        self.assertIn('1x  pass', done.stdout + done.stderr)

    def test_the_next_whittle_removes_the_work_folder_of_a_killed_one(self):
        proc, folder = self.start_hanging_whittle()
        proc.kill()  # TerminateProcess / SIGKILL: no clean-up
        proc.wait(30)
        self.assertIn(folder, self.work_folders())  # the kill left it
        for _ in range(50):  # Windows lets go of a killed process's files a moment later
            self.run_whittle()
            if folder not in self.work_folders():
                break
            time.sleep(0.2)
        self.assertEqual(self.work_folders(), [], 'a killed whittle\'s work folder stayed after the next whittle')

    def test_the_work_folder_of_a_whittle_that_still_runs_stays(self):
        proc, folder = self.start_hanging_whittle()
        self.run_whittle()
        self.assertIn(folder, self.work_folders(), 'a running whittle\'s work folder was removed')
        self.assertIsNone(proc.poll())

    def test_a_folder_that_is_not_known_to_be_whittles_stays(self):
        for name, owner in (('whittle-abcd1234', None), ('whittle-efgh5678', b''), ('whittle-ijkl9012', b'x')):
            os.mkdir(os.path.join(self.temp, name))
            with open(os.path.join(self.temp, name, 'keep.txt'), 'w') as f:
                f.write('mine')
            if owner is not None:
                with open(os.path.join(self.temp, name, '.whittle-owner'), 'wb') as f:
                    f.write(owner)
        self.run_whittle()
        self.assertEqual(self.work_folders(), ['whittle-abcd1234', 'whittle-efgh5678', 'whittle-ijkl9012'])


if __name__ == '__main__':
    unittest.main()
