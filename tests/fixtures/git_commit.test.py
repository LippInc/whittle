"""Fixture: the env target. A test that makes its own throwaway git repository and commits to it.

It passes in a terminal and fails inside a git hook, because git exports GIT_INDEX_FILE (and more) to hooks and
the inner `git add` then writes to the outer repository's index (verified 2026-12-18 on git 2.53, Windows and WSL).
"""
import os
import subprocess
import sys
import tempfile


def commit_in_fresh_repo():
    with tempfile.TemporaryDirectory() as repo:
        git = lambda *args: subprocess.run(['git', '-C', repo, *args], check=True, capture_output=True)
        git('init', '-q')
        with open(os.path.join(repo, 'a.txt'), 'w') as f:
            f.write('hello\n')
        git('add', 'a.txt')
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '-m', 'first')


if __name__ == '__main__':
    commit_in_fresh_repo()
    sys.exit(0)
