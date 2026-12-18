"""The failing check for pytest issue #15412, run from the top of any pytest source tree (a checkout or a whittle
candidate folder): exit 0 = the bug is absent, exit 1 with a TypeError = the bug is there.

pytest 9.2.0 (pull request #14647, merged as 32e3ddb2) made `approx([1.0, None], rel=1e-6)` raise
"TypeError: expected value must support abs(...) when relative tolerance is used". The test below is the regression
test from the upstream fix c04305d8 (pytest-dev/pytest, "approx: don't require abs() for non-numeric values when rel
is passed", MIT licence), copied word for word as a plain function.

It runs pytest from the tree's own src/ folder, so nothing is installed: the interpreter only needs pytest's
dependencies (colorama, iniconfig, packaging, pluggy, pygments). A tree straight from git lacks the generated
src/_pytest/_version.py, so one is written first (the same two lines in every tree).
"""
import os
import pathlib
import subprocess
import sys

TEST = '''from pytest import approx


def test_mixed_nonnumeric_with_explicit_rel() -> None:
    """Numbers next to non-numbers still honor an explicit rel (#15412)."""
    expected = approx([1.0, None], rel=1e-6)
    assert [1.0, None] == expected
    assert [1.0000005, None] == expected
    assert [1.00001, None] != expected
    assert [1.0, 0] != expected
    expected_map = approx({"a": 1.0, "b": "x"}, rel=1e-6)
    assert {"a": 1.0000005, "b": "x"} == expected_map
    assert {"a": 1.00001, "b": "x"} != expected_map
'''

version = pathlib.Path('src', '_pytest', '_version.py')
if not version.exists():
    version.write_text('version = "9.2.0.dev0"\nversion_tuple = (9, 2, 0, "dev0")\n')
test = pathlib.Path('testing', 'test_issue_15412.py')
test.write_text(TEST)
env = dict(os.environ, PYTHONPATH='src')
sys.exit(subprocess.call([sys.executable, '-m', 'pytest', str(test), '-q', '-p', 'no:cacheprovider'], env=env))
