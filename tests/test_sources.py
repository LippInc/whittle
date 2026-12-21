"""Every Python file in the repository compiles on the Python running the tests.

The README says Python 3.9 or newer; the CI runs 3.9. A file no test imports (tests/real/ablation.py, tools/) is still
something a reader runs, and syntax newer than 3.9 (an f-string reusing its own quotes inside, from 3.12) would only
show when they do. This test compiles them all, so the 3.9 CI run fails on one.
"""
import ast
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def syntax_errors(root):
    """(path, line, message) for each .py file under root that does not compile here; tests/heldout is left out (its
    cases hold broken Python on purpose: the input whittle shrinks)."""
    found = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [name for name in subfolders if name not in ('.git', '__pycache__')
                         and os.path.join(folder, name) != os.path.join(root, 'tests', 'heldout')]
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


def is_sentence(arg):
    """Whether an exit's argument is text (a string, an f-string, a concatenation): not a number or a name for one."""
    return isinstance(arg, (ast.JoinedStr, ast.BinOp)) or isinstance(arg, ast.Constant) and isinstance(arg.value, str)


def bare_exits(root):
    """(path, line) for each `raise SystemExit(...)` or `sys.exit(...)` under root that carries a sentence, not a code (a
    number, or a name like INTERNAL_ERROR for one): a sentence belongs in Refused, FileProblem or Usage
    (whittlelib/refusals.py), which say with what code whittle ends; a bare one would end with 3 by default."""
    found = []
    for folder, subfolders, files in os.walk(root):
        subfolders[:] = [name for name in subfolders if name not in ('.git', '__pycache__')]
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding='utf-8') as source:
                tree = ast.parse(source.read(), path)
            for node in ast.walk(tree):
                call = node.exc if isinstance(node, ast.Raise) else node if isinstance(node, ast.Call) else None
                if not isinstance(call, ast.Call):
                    continue
                named = call.func.id if isinstance(call.func, ast.Name) else \
                    f'{call.func.value.id}.{call.func.attr}' if isinstance(call.func, ast.Attribute) \
                    and isinstance(call.func.value, ast.Name) else ''
                exits = named == 'SystemExit' if isinstance(node, ast.Raise) else named == 'sys.exit'
                if exits and call.args and is_sentence(call.args[0]):
                    found.append((os.path.relpath(path, root), node.lineno))
    return found


class SourcesTest(unittest.TestCase):
    def test_every_python_file_compiles_here(self):
        self.assertEqual(syntax_errors(ROOT), [])

    def test_no_sentence_leaves_whittlelib_as_a_bare_system_exit(self):
        self.assertEqual(bare_exits(os.path.join(ROOT, 'whittlelib')), [])

    def test_a_bare_system_exit_with_a_sentence_is_named(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, 'bare.py'), 'w', encoding='utf-8') as bare:
                bare.write("raise SystemExit('whittle: a sentence')\n"
                           "raise SystemExit(f'whittle: {1}')\n"
                           "raise SystemExit(70)\nraise SystemExit(CODE)\nraise Refused('whittle: fine')\n")
            self.assertEqual(bare_exits(root), [('bare.py', 1), ('bare.py', 2)])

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
