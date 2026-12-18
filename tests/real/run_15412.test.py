"""Run whittle on a real regression, pytest issue #15412, next to what git bisect finds on it.

    python3 tests/real/run_15412.test.py [WORKDIR]

The first run clones pytest into WORKDIR (default: ./pytest-15412, about 20 MB) and makes a virtual environment there
with pytest's own dependencies (not pytest itself; this needs network and Python 3.10+, which pytest 9 requires).
Then, inside the clone, it runs:

  1. git bisect between 2eac0d6c (pytest before pull request #14647) and 32e3ddb2 (its merge): the first bad commit.
  2. whittle on the whole pull request (76 changed spots in 8 files, one file renamed): the lines that cause it.
  3. For comparison, whittle on that commit with the check a Shrink Ray or picire user would write: "the output
     contains the error message" (--match). It ends at the message line alone, an IndentationError whose traceback
     prints that line: the words match, the failure is another one.
  4. whittle on the commit git bisect named: the same lines as in 2, from inside that commit.

Both tools use the same failing check, tests/real/check_15412.test.py (the upstream regression test). Later runs
reuse WORKDIR. Commands print with short names: `python` is the virtual environment's. Its last output is in
docs/runs/pytest.txt (made by tests/real/readme_runs.test.py).
"""
import os
import pathlib
import shlex
import subprocess
import sys
import venv

HERE = pathlib.Path(__file__).resolve().parent
WHITTLE, CHECK = HERE.parents[1] / 'whittle.py', HERE / 'check_15412.test.py'
GOOD, BAD = '2eac0d6cfe0be3d2d49b86c3860ee00f60517813', '32e3ddb2379865c24201f9391086bfefd940b8e8'
DEPS = ["colorama>=0.4; sys_platform=='win32'", "exceptiongroup>=1; python_version<'3.11'", 'iniconfig>=1.0.1',
        'packaging>=22', 'pluggy>=1.5,<2', 'pygments>=2.7.2', "tomli>=1; python_version<'3.11'"]


SHORT = {str(WHITTLE): 'whittle.py', str(CHECK): 'tests/real/check_15412.test.py'}  # long paths, printed short


def run(*cmd, **kw):
    print('$', ' '.join(shlex.quote(SHORT.get(str(c), str(c))) for c in cmd), flush=True)  # as typed in a shell
    return subprocess.run([str(c) for c in cmd], **kw)


def main():
    if sys.version_info < (3, 10):
        sys.exit('pytest 9 needs Python 3.10 or newer for this example (whittle itself runs on 3.9)')
    work = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else 'pytest-15412').resolve()
    clone, env = work / 'pytest', work / 'venv'
    if not clone.exists():
        run('git', 'clone', '--quiet', 'https://github.com/pytest-dev/pytest', clone, check=True)
    python = env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    SHORT[str(python)] = 'python'
    if not python.exists():
        venv.create(env, with_pip=True)
        run(python, '-m', 'pip', 'install', '--quiet', *DEPS, check=True)
    os.chdir(clone)
    run('git', 'bisect', 'start', BAD, GOOD, check=True, stdout=subprocess.DEVNULL)
    try:
        run('git', 'bisect', 'run', python, CHECK, check=True, stdout=subprocess.DEVNULL)
        culprit = subprocess.run(['git', 'rev-parse', 'refs/bisect/bad'], capture_output=True, text=True,
                                 check=True).stdout.strip()
    finally:
        run('git', 'bisect', 'reset', check=True, capture_output=True)  # back to the branch (it has no --quiet)
    run('git', 'show', '--stat', '--format=git bisect: first bad commit %h "%s"', culprit)
    run(python, WHITTLE, 'diff', GOOD, BAD, '--', python, CHECK)
    run(python, WHITTLE, 'diff', culprit + '^', culprit, '--match', 'must support abs', '--', python, CHECK)
    run(python, WHITTLE, 'diff', culprit + '^', culprit, '--', python, CHECK)


if __name__ == '__main__':
    main()
