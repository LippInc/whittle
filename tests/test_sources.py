"""Every Python file in the repository compiles on the Python running the tests.

The README says Python 3.9 or newer; the CI runs 3.9. A file no test imports (tests/real/ablation.py, tools/) is still
something a reader runs, and syntax newer than 3.9 (an f-string reusing its own quotes inside, from 3.12) would only
show when they do. This test compiles them all, so the 3.9 CI run fails on one.
"""
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def syntax_errors(root):
    """(path, line, message) for each .py file under root that does not compile here."""
    found = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [name for name in subfolders if name not in ('.git', '__pycache__')]
        for name in sorted(files):
            if name.endswith('.py'):
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as source:
                    text = source.read()
                try:
                    compile(text, path, 'exec')
                except SyntaxError as error:
                    found.append((os.path.relpath(path, root), error.lineno, error.msg))
    return found


class SourcesTest(unittest.TestCase):
    def test_every_python_file_compiles_here(self):
        self.assertEqual(syntax_errors(ROOT), [])

    def test_a_file_that_does_not_compile_is_named(self):
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, 'tools'))
            with open(os.path.join(root, 'tools', 'broken.py'), 'w', encoding='utf-8') as broken:
                broken.write('def (:\n')
            with open(os.path.join(root, 'fine.py'), 'w', encoding='utf-8') as fine:
                fine.write('x = 1\n')
            self.assertEqual([path for path, line, message in syntax_errors(root)], [os.path.join('tools', 'broken.py')])


if __name__ == '__main__':
    unittest.main()
