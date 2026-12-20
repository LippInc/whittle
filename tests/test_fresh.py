"""A fresh attacker's breaks on 340d5ef (kickoff/free/strict-c/attack-fresh-report.md): c36, Go's panic read by its
frame line alone; c33, Rust's HashMap printed in a new order each run; c05, jq's `name/0` masked as a path.

Run from the repository root:   python -m unittest discover -s tests -p test_fresh.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_cli import CliTest, PY, read, whittle  # noqa: E402
from whittlelib.fingerprint import signature, strict  # noqa: E402
from whittlelib.masking import mask  # noqa: E402
from whittlelib.output import InputScope  # noqa: E402


# Go's own output, as `go run` printed it on GitHub's Linux runner (q41fresh/out/ci/c36-go-panic-same-line.pre.txt
# and c15-go-data.pre.txt); no Go is installed where these tests were written
C36_INDEX = ('panic: runtime error: index out of range [12] with length 10\n\n'
             'goroutine 1 [running]:\nmain.main()\n'
             '\t/home/runner/work/_temp/work/c36-go-panic-same-line/main.go:41 +0x43e\nexit status 2\n')
C15_INDEX = ('panic: runtime error: index out of range [3] with length 3\n\n'
             'goroutine 1 [running]:\nmain.parseRow({0x1524fed4770?, 0x1524ff48750?})\n'
             '\t/home/runner/work/_temp/work/c15-go-data/main.go:23 +0xa5\nmain.main()\n'
             '\t/home/runner/work/_temp/work/c15-go-data/main.go:43 +0x1dc\nexit status 2\n')
# the same line's other crash, in the form Go prints a nil dereference (written here, not captured)
C36_NIL = ('panic: runtime error: invalid memory address or nil pointer dereference\n'
           '[signal SIGSEGV: segmentation violation code=0x1 addr=0x8 pc=0x48f2b6]\n\n'
           'goroutine 1 [running]:\nmain.main()\n'
           '\t/home/runner/work/_temp/work/c36-go-panic-same-line/main.go:41 +0x1d6\nexit status 2\n')
# a panic raised while a deferred function ran (Go's runtime frame above the program's), and the runtime's own error
RECOVERED = ('panic: first [recovered]\n\tpanic: second\n\n'
             'goroutine 1 [running]:\npanic({0x4b2e40?, 0x4e7c90?})\n\t/usr/local/go/src/runtime/panic.go:770 +0x132\n'
             'main.cleanup()\n\t/src/app/main.go:9 +0x45\nmain.main()\n\t/src/app/main.go:14 +0x2f\n'
             '\ngoroutine 6 [chan receive]:\nmain.worker()\n\t/src/app/work.go:3 +0x11\nexit status 2\n')
DEADLOCK = ('fatal error: all goroutines are asleep - deadlock!\n\n'
            'goroutine 1 [chan receive]:\nmain.main()\n\t/src/app/main.go:5 +0x2d\nexit status 2\n')


class GoPanicTest(unittest.TestCase):
    def setUp(self):
        work = os.path.join(tempfile.gettempdir(), 'whittle-fresh001')
        self.scope = InputScope(work, paths=[os.path.join(os.getcwd(), 'graph.txt')], names=['graph.txt'])

    def test_a_go_panic_is_read_by_its_message_and_frame(self):
        self.assertEqual(signature(C36_INDEX), 'panic: runtime error: index out of range [N] with length N in main.main')
        self.assertEqual(signature(C36_INDEX, self.scope),
                         'panic: runtime error: index out of range [N] with length N in main.main (main.go:41)')
        self.assertEqual(signature(C15_INDEX), 'panic: runtime error: index out of range [N] with length N in main.parseRow')
        self.assertIn('in main.cleanup', signature(RECOVERED))  # not Go's runtime frame above it
        self.assertIn('panic: first [recovered] panic: second', signature(RECOVERED))
        self.assertEqual(signature(DEADLOCK), 'fatal error: all goroutines are asleep - deadlock! in main.main')

    def test_two_crashes_on_one_line_are_two_failures(self):
        for scope in (None, self.scope):
            self.assertNotEqual(signature(C36_INDEX, scope), signature(C36_NIL, scope))
            self.assertNotEqual(strict(C36_INDEX, 'n 10\nedge 12 3\n', scope), strict(C36_NIL, 'n 10\nedge 7 2\n', scope))
        # where it ran is no part of it: the same crash from another folder (a copy) reads the same
        moved = C36_INDEX.replace('/home/runner/work/_temp/work/c36-go-panic-same-line', '/tmp/x')
        self.assertEqual(signature(C36_INDEX, self.scope), signature(moved, self.scope))

    def test_a_panic_with_no_goroutines_under_it_is_no_go_crash(self):
        self.assertNotIn('in main', signature('panic: not really\nexit status 1\n'))


# c36 in small, for a CLI run without Go: the program's lines as main.go reads them, its crashes printed as Go prints
# them, exit 1 as `go run` exits. `n K` makes K empty slots, `node I V` fills one, `edge A B` links A to B (line 41).
GRAPH = r'''import sys
nodes = None
for line in open(sys.argv[1]).read().split('\n'):
    w = line.split()
    if not w:
        continue
    if w[0] == 'n':
        nodes = [None] * int(w[1])
    elif w[0] == 'node':
        nodes[int(w[1])] = int(w[2])
    elif w[0] == 'edge' and nodes is not None:
        a = int(w[1])
        if a >= len(nodes):
            msg = f'panic: runtime error: index out of range [{a}] with length {len(nodes)}\n'
        elif nodes[a] is None:
            msg = ('panic: runtime error: invalid memory address or nil pointer dereference\n'
                   '[signal SIGSEGV: segmentation violation code=0x1 addr=0x8 pc=0x48f2b6]\n')
        else:
            continue
        sys.stderr.write(msg + '\ngoroutine 1 [running]:\nmain.main()\n\t/src/graph/main.go:41 +0x43e\n'
                         'exit status 2\n')
        sys.exit(1)
print('total')
'''


class GoPanicShrinkTest(CliTest):
    def test_the_answer_crashes_as_the_original_not_another_way_on_its_line(self):
        # the planted crash needs `n 10` and `edge 12 3`; dropping `node 7 1` makes `edge 7 2` crash first, on the same
        # line, with a nil dereference: on 340d5ef both read `exit 1: in main.go:41`, the search took the nil one, and
        # only the final check's line rule caught it ("prints a line the original never did ... searches again")
        rows = ['n 10'] + [f'node {i} {i}' for i in range(10)] + ['edge 7 2', 'edge 1 2', 'edge 12 3']
        path = self.write('graph.txt', '\n'.join(rows) + '\n')
        prog = self.write('graph.py', GRAPH)
        code, out = whittle('shrink', path, '-j', '1', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('target: exit 1: panic: runtime error: index out of range [N] with length N in main.main', out)
        self.assertNotIn('searches again', out)
        self.assertNotIn('nil pointer', out)
        answer = read(os.path.join(self.dir, 'graph.whittled.txt'))
        self.assertIn(b'edge 12', answer, out)
        self.assertNotIn(b'edge 7', answer, out)


if __name__ == '__main__':
    unittest.main()
