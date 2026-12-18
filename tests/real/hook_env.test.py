"""A real failure that only happens in one environment: a test passes in the terminal and fails inside a git hook.

    python3 tests/real/hook_env.test.py

tests/fixtures/git_commit.test.py makes its own throwaway repository and commits to it, as many test suites do. Run
from a pre-commit hook under `git commit -a`, it fails, because git exports GIT_INDEX_FILE (and more) to hooks and
the inner `git add` then writes into the outer commit's index, whose files the inner repository does not have.

The failure exists only while the hook runs (the outer commit holds that index), so whittle runs inside the hook:
this script saves the terminal's environment, makes a scratch repository whose pre-commit hook saves its own
environment and then runs whittle from the terminal's environment, and commits (-j 1: see main). Nothing is kept:
it all lives in a temp folder, and the scratch repository's commit is the only one touched.
"""
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
WHITTLE, TEST = HERE.parents[1] / 'whittle.py', HERE.parent / 'fixtures' / 'git_commit.test.py'


def save_env(path):
    """One KEY=VALUE per line; a value with a line break (\\n or \\r, a trailing one too) is left out."""
    lines = [f'{k}={v}\n' for k, v in os.environ.items() if '\n' not in v and '\r' not in v]
    path.write_text(''.join(lines), encoding='utf-8')


def in_hook(work):
    """Runs as the pre-commit hook: save the hook's environment, then run whittle from the terminal's one."""
    save_env(work / 'hook.env')
    terminal = dict(line.split('=', 1) for line in (work / 'terminal.env').read_text(encoding='utf-8').splitlines())
    done = subprocess.run([sys.executable, str(WHITTLE), 'diff', str(work / 'terminal.env'), str(work / 'hook.env'), '-j', '1',
                           '--env', '--', sys.executable, str(TEST)], env=terminal, capture_output=True, text=True)
    (work / 'whittle.txt').write_text(done.stdout + done.stderr, encoding='utf-8')


def main():
    with tempfile.TemporaryDirectory() as folder:
        work = pathlib.Path(folder)
        repo = work / 'repo'
        git = lambda *args: subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c',
                                            'user.email=t@example.invalid', *args], check=True, capture_output=True)
        repo.mkdir()
        git('init', '-q')
        for name in ('a.txt', 'b.txt'):
            (repo / name).write_text('one\n')
        git('add', '.')
        git('commit', '-q', '-m', 'first')
        hook = repo / '.git' / 'hooks' / 'pre-commit'
        hook.write_text(f'#!/bin/sh\nexec "{pathlib.Path(sys.executable).as_posix()}" "{pathlib.Path(__file__).as_posix()}" '
                        f'--in-hook "{work.as_posix()}"\n', newline='\n')
        hook.chmod(0o755)
        save_env(work / 'terminal.env')
        (repo / 'a.txt').write_text('two\n')
        # The hook runs whittle here. The commit itself then fails too ("invalid object ... Error building trees"): every
        # run of the test wrote into this commit's index, which is the bug. -j 1, because parallel runs would race for
        # that one shared index and fail in different ways.
        outer = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit',
                                '-q', '-a', '-m', 'second'], capture_output=True, text=True)
        print('$ git commit -a  (the outer commit, in the scratch repository)\n' + outer.stderr.strip())
        print('$ whittle diff terminal.env hook.env --env -j 1 -- python3 tests/fixtures/git_commit.test.py  (in the hook)')
        print((work / 'whittle.txt').read_text(encoding='utf-8'), end='')


if __name__ == '__main__':
    in_hook(pathlib.Path(sys.argv[2])) if sys.argv[1:2] == ['--in-hook'] else main()
