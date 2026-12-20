"""Windows: a run starts suspended and gets a Job Object of its own a moment later (processes.windows_jobs). A whittle
killed in that moment left the run behind, suspended for good and holding its work folder: 10 such runs were found
after one night of kill tests. Whittle's home job (Jobs.home) must end it with whittle."""
import os
import subprocess
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from whittlelib.processes import JOBS  # noqa: E402

# whittle run as a program, killed (TerminateProcess) right after its first run started suspended, before the run is
# put into a job of its own: the kill lands inside the moment the home job is for, every time
KILLED_BEFORE_THE_JOB = '''
import os, sys
sys.path.insert(0, sys.argv[1])
from whittlelib import cli, processes
def adopt(proc):
    print('RUN', proc.pid, flush=True)
    os.kill(os.getpid(), 9)
processes.JOBS.adopt = staticmethod(adopt)
sys.exit(cli.main(['check', '--runs', '1', '--', sys.executable, '-c', 'import time; time.sleep(300)'],
                  as_program=True))
'''


def alive(pid):
    out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
    return str(pid) in out


@unittest.skipUnless(os.name == 'nt' and JOBS, 'Windows Job Objects only')
class HomeJobTest(unittest.TestCase):
    def test_a_run_killed_with_whittle_before_it_has_a_job_ends_too(self):
        done = subprocess.run([sys.executable, '-c', KILLED_BEFORE_THE_JOB, ROOT], capture_output=True, text=True,
                              timeout=60)
        said = done.stdout.split()
        self.assertIn('RUN', said, done.stdout + done.stderr)
        pid = int(said[said.index('RUN') + 1])
        for _ in range(100):
            if not alive(pid):
                break
            time.sleep(0.1)
        else:
            subprocess.run(['taskkill', '/F', '/PID', str(pid)], capture_output=True)
            self.fail('a run started suspended outlived the whittle killed before the run had a job of its own')
        self.assertEqual(done.returncode, 9, done.stderr)

    def test_a_whittle_in_its_home_job_still_gives_its_own_exit_code(self):
        # whittle's process is in the job that its end closes: the job must not change how whittle ends
        for code in (0, 1, 3):
            done = subprocess.run([sys.executable, '-c', 'import sys; sys.path.insert(0, sys.argv[1]); '
                                   'from whittlelib.processes import JOBS; JOBS.home(); sys.exit(int(sys.argv[2]))',
                                   ROOT, str(code)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, code, done.stderr)


if __name__ == '__main__':
    unittest.main()
