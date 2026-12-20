"""A fresh attacker's breaks on 340d5ef (kickoff/free/strict-c/attack-fresh-report.md): c36, Go's panic read by its
frame line alone; c33, Rust's HashMap printed in a new order each run; c05, jq's `name/0` masked as a path.

Run from the repository root:   python -m unittest discover -s tests -p test_fresh.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time  # process_time: load elsewhere cannot fail a speed check
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_cli import CliTest, PY, read, whittle  # noqa: E402
from whittlelib.fingerprint import signature, strict  # noqa: E402
from whittlelib.masking import mask  # noqa: E402
try:  # not in 340d5ef, where these tests are first run to see them fail
    from whittlelib.masking import sorted_maps  # noqa: E402
except ImportError:
    def sorted_maps(text):
        return text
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


# rustc --test's report of the attacker's registry.rs (q41fresh/cases/c33-rust-hashmap-order), run twice here with
# rustc 2021 edition on Windows: the HashMap printed in another order each run
C33 = ('running 3 tests\ntest tests::counts_services ... ok\ntest tests::all_services_are_healthy_after_restart ... FAILED\n'
       'test tests::sum_is_55 ... ok\n\nfailures:\n\n---- tests::all_services_are_healthy_after_restart stdout ----\n\n'
       "thread 'tests::all_services_are_healthy_after_restart' (182280) panicked at registry.rs:46:9:\n"
       'assertion `left == right` failed: registry state: {MAP}\n  left: 5\n right: 6\n'
       'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n\n\nfailures:\n'
       '    tests::all_services_are_healthy_after_restart\n\n'
       'test result: FAILED. 2 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s\n')
RUN_1 = ('{"billing": Service { port: 8001, healthy: true }, "auth": Service { port: 8000, healthy: true }, '
         '"mail": Service { port: 8003, healthy: false }, "search": Service { port: 8002, healthy: true }, '
         '"cache": Service { port: 8004, healthy: true }, "queue": Service { port: 8005, healthy: true }}')
RUN_2 = ('{"cache": Service { port: 8004, healthy: true }, "search": Service { port: 8002, healthy: true }, '
         '"mail": Service { port: 8003, healthy: false }, "auth": Service { port: 8000, healthy: true }, '
         '"billing": Service { port: 8001, healthy: true }, "queue": Service { port: 8005, healthy: true }}')


class PrintedMapTest(unittest.TestCase):
    def test_a_map_printed_in_another_order_is_the_same_failure(self):
        one, two = C33.replace('{MAP}', RUN_1), C33.replace('{MAP}', RUN_2)
        self.assertEqual(signature(one), signature(two))
        source = 'fn build() { m.insert(name.to_string(), Service { port: 8000 + i, healthy: true }); }'
        self.assertEqual(strict(one, source), strict(two, source))
        # Python's dict prints in insertion order, the program's: its 'single-quoted' keys keep their order
        self.assertNotEqual(mask("{'b': 'x', 'a': 'y'}"), mask("{'a': 'y', 'b': 'x'}"))
        self.assertEqual(mask('{"a": {"y": 1, "x": 2}, "b": 3}'), mask('{"b": 3, "a": {"x": 2, "y": 1}}'))  # inside

    def test_a_map_whose_values_differ_still_differs(self):
        other = RUN_1.replace('"mail": Service { port: 8003, healthy: false }',
                              '"mail": Service { port: 8003, healthy: true }').replace(
            '"auth": Service { port: 8000, healthy: true }', '"auth": Service { port: 8000, healthy: false }')
        self.assertNotEqual(signature(C33.replace('{MAP}', RUN_1)), signature(C33.replace('{MAP}', other)))
        self.assertNotEqual(mask('{"a": "x", "b": "y"}'), mask('{"a": "y", "b": "x"}'))  # keys keep their values
        self.assertNotEqual(mask('{"a": "x, y", "b": "z"}'), mask('{"a": "x", "b": "y, z"}'))  # a , in quoted text
        self.assertEqual(mask('{"b}": 1, "a{": 2}'), mask('{"a{": 2, "b}": 1}'))  # a brace in quoted text
        # mask() reads such quoted text as <str> after: the map's own reading, before that
        self.assertEqual(sorted_maps('{"b}": 1, "a{": 2}'), '{"a{": 2, "b}": 1}')
        self.assertEqual(sorted_maps('{"b": "x, y", "a": 1}'), '{"a": 1, "b": "x, y"}')

    def test_what_is_no_map_is_left_in_its_order(self):
        self.assertEqual(mask('Service { zone: 8000, area: 1 }'), 'Service { zone: N, area: N }')  # a struct's fields
        for text in ['{"bee": 1, "ant": 2',  # never closed
                     '{"bee": 1, "ant": (2}',  # brackets that do not pair
                     '{"bee": 1, ant: 2}',  # an item that is not `quoted key: value`
                     '{"bee": 1,\n"ant": 2}']:  # over two lines
            masked = mask(text)
            self.assertLess(masked.index('bee'), masked.index('ant'), text)
        hostile = '{"a": ' * 50000 + '1' + '}' * 50000  # maps inside maps, deeper than MAP_SPAN: read in its order
        start = time.process_time()
        self.assertEqual(sorted_maps(hostile), hostile)
        self.assertLess(time.process_time() - start, 2)


# c33 in small: six services in the program, those the input marks down are down, and the failure prints the registry
# as Rust prints a HashMap, in a new order each run
REGISTRY = r'''import random, sys
up = {name: True for name in ["auth", "billing", "search", "mail", "cache", "queue"]}
for line in open(sys.argv[1]).read().split("\n"):
    if line.startswith("down ") and line[5:] in up:
        up[line[5:]] = False
if not all(up.values()):
    items = [f'"{name}": Service {{ port: {8000 + i}, healthy: {str(ok).lower()} }}' for i, (name, ok) in enumerate(up.items())]
    random.shuffle(items)
    print("thread 'tests::all_services_are_healthy_after_restart' panicked at registry.rs:46:9:")
    print("assertion `left == right` failed: registry state: {" + ", ".join(items) + "}")
    print(f"  left: {sum(up.values())}\n right: 6")
    sys.exit(101)
'''


class PrintedMapShrinkTest(CliTest):
    def test_a_failure_that_prints_a_map_in_random_order_is_shrunk_not_refused(self):
        path = self.write('ops.txt', ''.join(f'note {i}\n' for i in range(12)) + 'down mail\n'
                          + ''.join(f'note {i}\n' for i in range(12, 20)))
        prog = self.write('registry.py', REGISTRY)
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('more than one way', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(read(os.path.join(self.dir, 'ops.whittled.txt')).strip(), b'down mail')


# jq 1.7's own words (run here on WSL: `echo {} | jq currency_symbol`, then `jq 'currency_symbol(1)'`)
JQ_0 = 'jq: error: currency_symbol/0 is not defined at <top-level>, line 1:\ncurrency_symbol\njq: 1 compile error\n'
JQ_1 = 'jq: error: currency_symbol/1 is not defined at <top-level>, line 1:\ncurrency_symbol(1)\njq: 1 compile error\n'


class ArityTest(unittest.TestCase):
    def test_a_function_named_by_its_arity_keeps_it(self):
        self.assertIn('currency_symbol/0 is not defined', signature(JQ_0))
        self.assertNotEqual(signature(JQ_0), signature(JQ_1))
        self.assertNotEqual(strict(JQ_0, 'def pretty: currency_symbol;'), strict(JQ_1, 'def pretty: currency_symbol;'))
        self.assertNotEqual(mask('UndefinedFunctionError: function Billing.total/1 is undefined or private'),
                            mask('UndefinedFunctionError: function Billing.total/2 is undefined or private'))

    def test_real_paths_still_mask(self):
        for text, masked in [('open src/a.py failed', 'open <path> failed'), ('at /tmp/x/y.txt', 'at <path>'),
                             ('C:\\x\\y.txt here', '<path> here'), ('GET /user/123 failed', 'GET <path> failed'),
                             ('see items/3/edit', 'see <path>'), ('in out/run2', 'in out/runN')]:
            self.assertEqual(mask(text), masked, text)

    def test_prose_with_a_slash_is_not_a_path(self):
        # a slash inside a word joins two words of a message, it starts no path: `int/float` and `int/str` were
        # one failure, and so were `read/write` and `read/only`
        for one, other in [('TypeError: expected int/float, got str', 'TypeError: expected int/str, got str'),
                           ('read/write failed', 'read/only failed'), ('bad unit km/h', 'bad unit km/s')]:
            self.assertNotEqual(mask(one), mask(other), one)
        self.assertEqual(mask('I/O error and/or more'), 'I/O error and/or more')


@unittest.skipUnless(shutil.which('jq'), 'jq not installed')
class JqShrinkTest(CliTest):
    def test_an_undefined_function_keeps_its_arity_in_the_answer(self):
        # c05: the filter calls currency_symbol (arity 0), defined nowhere; an answer calling currency_symbol(x)
        # fails with currency_symbol/1, another error, which read as the same on 340d5ef
        path = self.write('report.jq', 'def money: . * 100 | round / 100;\n'
                                       'def currency_symbol(x): x;\n'
                                       'def pretty: currency_symbol + (. | tostring);\n'
                                       'def priced: currency_symbol(money);\n'
                                       '[.[] | money] | pretty\n')
        data = self.write('orders.json', '[1.5, 2.25]\n')
        code, out = whittle('shrink', path, '--', 'jq', '-f', '{}', data)
        self.assertIn('currency_symbol/0 is not defined', out)
        self.assertNotIn('<path>', out)
        answer = os.path.join(self.dir, 'report.whittled.jq')
        done = subprocess.run(['jq', '-f', answer, data], capture_output=True, text=True)
        self.assertIn('currency_symbol/0 is not defined', done.stderr, out)


if __name__ == '__main__':
    unittest.main()
