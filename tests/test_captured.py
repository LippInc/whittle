"""Signatures over REAL tool output, captured on this machine and on GitHub runners.

whittle tells failures apart by reading tool output, but most unit tests feed it hand-written
imitations of that output — and an imitation can drift from the real format, so a test can pass
while whittle misreads the real tool. Each test here reads a raw capture (stdout+stderr together,
exactly as the tool printed it, tests/fixtures/captured/<tool>/) and checks that the fingerprint
names the bug, that the same bug in another folder and three lines lower reads the same, and that
another bug of the same kind reads differently. The captures and their sources (with the tool
version, os and command in capture.json) live next to the tests, so what a test shows can be
re-run by hand: the sources are the inputs, named input.<ext> (or as the tool demands).

Run from the repository root with only the standard library:   python -m unittest tests.test_captured -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.output import InputScope  # noqa: E402
from whittlelib.fingerprint import signature  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTURED = os.path.join(ROOT, "tests", "fixtures", "captured")
# the captures were taken in a scratch folder and its user folder replaced by C:/Users/user,
# so the scopes below use the scrubbed root, exactly as the paths are printed in the captures
WIN_ROOT = "C:/Users/user/AppData/Local/Temp/wcapgen/win"  # as captured, scrubbed
WSL_TMP = "/tmp/wcap"  # as captured in WSL
RUNNER_ROOT = "/home/runner/work/_temp/work"  # where the runner cases lived on GitHub's runner
TMP = os.path.join(tempfile.gettempdir(), "whittle-ws")
# node prints a stack frame's whole path, here a Windows one (C:\...\input.js): a whittle on Linux or macOS never sees
# its input under such a path, so these captures are read on Windows only
WINDOWS_PATHS = "captured on Windows: its stack frames name the input by a Windows path"


def captured(tool, name):
    """A capture as the tool printed it (UTF-8)."""
    with open(os.path.join(CAPTURED, tool, name), encoding="utf-8") as f:
        return f.read()


class CapturedToolOutputTest(unittest.TestCase):
    """signature() over real captures: names bug A, same bug elsewhere/lower reads the same, another bug reads
    differently."""

    def signature(self, tool, name, scope):
        return signature(captured(tool, name), scope)

    # ---- WSL: gcc 13.3.0, clang 18.1.3, jq 1.7, valgrind 3.22.0, gcc 13.3.0 + AddressSanitizer ----

    def test_gcc_real_output_undeclared_identifier_is_named(self):
        # gcc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0, Ubuntu 24.04 in WSL2
        scope = InputScope(WSL_TMP + "/gcc", names=["input.c"])
        a = self.signature("gcc", "a.txt", scope)
        self.assertIn("error: \u2018total\u2019 undeclared", a)
        self.assertEqual(a, self.signature("gcc", "a2.txt", scope),
                         "the same bug in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("gcc", "b.txt", scope),
                            "another undeclared name is another failure")

    def test_clang_real_output_undeclared_identifier_is_named(self):
        # Ubuntu clang version 18.1.3 (1ubuntu1)
        scope = InputScope(WSL_TMP + "/clang", names=["input.c"])
        a = self.signature("clang", "a.txt", scope)
        self.assertIn("error: use of undeclared identifier 'total'", a)
        self.assertEqual(a, self.signature("clang", "a2.txt", scope),
                         "the same bug in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("clang", "b.txt", scope),
                            "another undeclared name is another failure")

    def test_jq_real_output_bad_data_is_named(self):
        # jq-1.7: the filter asks rows for a price, one row is a number, another data holds a string
        scope = InputScope(WSL_TMP + "/jq", names=["input.json"])
        a = self.signature("jq", "a.txt", scope)
        self.assertIn('error: Cannot index number with string "price"', a)
        self.assertEqual(a, self.signature("jq", "a2.txt", scope),
                         "the same bad data in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("jq", "b.txt", scope),
                            "another data error is another failure")

    def test_valgrind_real_output_invalid_read_is_named(self):
        # valgrind-3.22.0
        scope = InputScope(WSL_TMP + "/valgrind", names=["input.c"])
        a = self.signature("valgrind", "a.txt", scope)
        self.assertIn("Invalid read of size N in get_cell", a)
        self.assertEqual(a, self.signature("valgrind", "a2.txt", scope),
                         "the same invalid read in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("valgrind", "b.txt", scope),
                            "an invalid write in another function is another failure")

    def test_gcc_asan_real_output_heap_overflow_is_named(self):
        # gcc 13.3.0 -fsanitize=address, Ubuntu 24.04 in WSL2
        # whittle once read only ASAN's first `==N==ERROR:` line, so the `WRITE of size N` / `READ of size N` line
        # under it was lost and a heap write overflow and a heap read overflow read as one failure; now the access
        # and the program's innermost function are kept (sanitizer_report in output.py)
        scope = InputScope(WSL_TMP + "/gcc-asan", names=["input.c"])
        a = self.signature("gcc-asan", "a.txt", scope)
        self.assertIn("AddressSanitizer: heap-buffer-overflow WRITE of size N in main", a)
        self.assertEqual(a, self.signature("gcc-asan", "a2.txt", scope),
                         "the same overflow in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("gcc-asan", "b.txt", scope),
                            "a read overflow is another failure than a write overflow")

    # ---- Windows ----

    def test_rustc_real_output_type_error_is_named(self):
        # rustc 1.94.0 (4a4ef493e 2026-03-02), Windows
        scope = InputScope(TMP, names=["input.rs"])
        a = self.signature("rustc", "a.txt", scope)
        self.assertIn("error[E0308]: mismatched types expected `String`, found `usize`", a)
        self.assertEqual(a, self.signature("rustc", "a2.txt", scope),
                         "the same type error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("rustc", "b.txt", scope),
                            "an unknown name is another failure than a type error")

    def test_rustc_real_output_runtime_panic_is_named(self):
        # rustc 1.94.0, Windows: the binary is run after the compile
        scope = InputScope(TMP, names=["input.rs"])
        a = self.signature("rustc-panic", "a.txt", scope)
        self.assertIn("panicked at input.rs:N:N: index out of bounds", a)
        self.assertEqual(a, self.signature("rustc-panic", "a2.txt", scope),
                         "the same panic in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("rustc-panic", "b.txt", scope),
                            "an unwrap of None is another failure than an index out of bounds")

    def test_cargo_real_output_build_error_is_named(self):
        # cargo 1.94.0 (85eff7c80 2026-01-15), Windows, a crate with no dependencies
        scope = InputScope(WIN_ROOT + "/cargo", names=["main.rs"])
        a = self.signature("cargo", "a.txt", scope)
        self.assertIn("error[E0425]: cannot find value `totals` in this scope", a)
        self.assertEqual(a, self.signature("cargo", "a2.txt", scope),
                         "the same build error in a crate in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("cargo", "b.txt", scope),
                            "a type error is another failure than an unknown name")

    def test_javac_real_output_compile_error_is_named(self):
        # javac 21.0.12.1, Windows
        scope = InputScope(TMP, names=["input.java"])
        a = self.signature("javac", "a.txt", scope)
        self.assertIn("error: cannot find symbol", a)
        self.assertIn("variable totals", a)
        self.assertEqual(a, self.signature("javac", "a2.txt", scope),
                         "the same compile error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("javac", "b.txt", scope),
                            "incompatible types are another failure than an unknown symbol")

    def test_junit5_real_output_failed_assertion_is_named(self):
        # openjdk 21.0.12.1 + JUnit console launcher (standalone jar), Windows
        scope = InputScope(TMP, names=["Input.java"])
        a = self.signature("junit5", "a.txt", scope)
        self.assertIn("Input:addsUp(): AssertionFailedError: expected: <N> but was: <N>", a)
        self.assertEqual(a, self.signature("junit5", "a2.txt", scope),
                         "the same failed assertion in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("junit5", "b.txt", scope),
                            "another test's failed assertion is another failure")

    @unittest.skipUnless(os.name == "nt", WINDOWS_PATHS)
    def test_node_real_output_thrown_error_is_named(self):
        # node v24.14.0, Windows
        scope = InputScope(WIN_ROOT + "/node", names=["input.js"])
        a = self.signature("node", "a.txt", scope)
        self.assertIn("Error: cart holds no rows in cartTotal", a)
        self.assertEqual(a, self.signature("node", "a2.txt", scope),
                         "the same thrown error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("node", "b.txt", scope),
                            "another thrown message is another failure")

    @unittest.skipUnless(os.name == "nt", WINDOWS_PATHS)
    def test_node_test_real_output_failed_assert_is_named(self):
        # node v24.14.0 --test, Windows
        scope = InputScope(WIN_ROOT + "/node-test", names=["input.test.js"])
        a = self.signature("node-test", "a.txt", scope)
        self.assertIn("totals with coupon: AssertionError [ERR_ASSERTION]: N == N", a)
        self.assertEqual(a, self.signature("node-test", "a2.txt", scope),
                         "the same failed assert in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("node-test", "b.txt", scope),
                            "another test's failed assert is another failure")

    def test_tsc_real_output_type_error_is_named(self):
        # tsc Version 7.1.2, Windows
        scope = InputScope(TMP, names=["input.ts"])
        a = self.signature("tsc", "a.txt", scope)
        self.assertIn("error TS2322: Type 'string' is not assignable to type 'number'.", a)
        self.assertEqual(a, self.signature("tsc", "a2.txt", scope),
                         "the same type error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("tsc", "b.txt", scope),
                            "an unknown property is another failure than a type error")

    def test_dotnet_real_output_build_error_is_named(self):
        # dotnet 9.0.311, Windows: an SDK-style project built offline
        # whittle once read MSBuild's project path in [...] into the diagnostic's message, and only a run-folder
        # prefix was stripped from paths: the same error read `[app.csproj]` when the project sat at the root but
        # `[<path>` when it sat one folder deeper; now only the project's file name is kept (project_tail in output.py)
        # the capture's Windows paths are folded into the scope only on Windows; on Linux the tail alone is read
        # (no scope: the project's name is kept whatever folder the path names)
        scope = InputScope(WIN_ROOT + "/dotnet", names=["input.cs", "app.csproj"]) if os.name == "nt" else None
        a = self.signature("dotnet", "a.txt", scope)
        self.assertIn("error CS0103: The name 'totals' does not exist in the current context", a)
        self.assertEqual(a, self.signature("dotnet", "a2.txt", scope),
                         "the same build error in a project in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("dotnet", "b.txt", scope),
                            "a conversion error is another failure than an unknown name")

    def test_mypy_real_output_type_error_is_named(self):
        # mypy 1.14.1 --strict, Windows
        scope = InputScope(TMP, names=["input.py"])
        a = self.signature("mypy", "a.txt", scope)
        self.assertIn('error: Incompatible types in assignment (expression has type "str", variable has'
                      ' type "int")', a)
        self.assertEqual(a, self.signature("mypy", "a2.txt", scope),
                         "the same type error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("mypy", "b.txt", scope),
                            "a bad list item is another failure than a bad assignment")

    def test_flake8_real_output_undefined_name_is_named(self):
        # flake8 7.1.1 (pyflakes 3.2.0), Windows
        scope = InputScope(TMP, names=["input.py"])
        a = self.signature("flake8", "a.txt", scope)
        self.assertIn("F821: undefined name 'totals'", a)
        self.assertEqual(a, self.signature("flake8", "a2.txt", scope),
                         "the same lint error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("flake8", "b.txt", scope),
                            "another undefined name is another failure")

    def test_pylint_real_output_undefined_variable_is_named(self):
        # pylint 3.3.5, Windows
        scope = InputScope(TMP, names=["input.py"])
        a = self.signature("pylint", "a.txt", scope)
        self.assertIn("E0602: Undefined variable 'totals'", a)
        self.assertEqual(a, self.signature("pylint", "a2.txt", scope),
                         "the same lint error in another folder, three lines lower")
        self.assertNotEqual(a, self.signature("pylint", "b.txt", scope),
                            "another undefined variable is another failure")

    # ---- captures taken on GitHub's ubuntu runner (copied verbatim; one real capture each) ----
    # a2.txt there is DERIVED from a.txt by changing only the runner's folder path and the line numbers
    # (+3): a second real capture could not be made here. So assertEqual(a, a2) only shows the
    # fingerprint is stable across those two edits — it is not a second real run — and there is no
    # b.txt: nothing to tell apart.

    def test_go_test_real_output_failed_test_is_named(self):
        # go test on GitHub's ubuntu runner (version not printed in the capture)
        scope = InputScope(RUNNER_ROOT, names=["cart_test.go", "cart.go"])
        a = self.signature("go-test", "a.txt", scope)
        self.assertIn("TestTotalWithCoupon: cart_test.go:N: Total = N, want N", a)
        self.assertEqual(a, self.signature("go-test", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")

    def test_go_build_real_output_compile_error_is_named(self):
        # go build on GitHub's ubuntu runner
        scope = InputScope(RUNNER_ROOT, names=["main.go"])
        a = self.signature("go-build", "a.txt", scope)
        self.assertIn("declared and not used: unusedCount", a)
        self.assertEqual(a, self.signature("go-build", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")

    def test_go_panic_real_output_runtime_panic_is_named(self):
        # go run on GitHub's ubuntu runner
        scope = InputScope(RUNNER_ROOT, names=["main.go"])
        a = self.signature("go-panic", "a.txt", scope)
        self.assertIn("panic: runtime error: index out of range [N] with length N", a)
        self.assertEqual(a, self.signature("go-panic", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")

    def test_phpunit_real_output_failed_assertion_is_named(self):
        # PHPUnit 10.5.67 on GitHub's ubuntu runner
        scope = InputScope(RUNNER_ROOT, names=["PriceTest.php", "Price.php"])
        a = self.signature("phpunit", "a.txt", scope)
        self.assertIn("PriceTest::testSplitsEvenly: Failed asserting that two arrays are identical.", a)
        self.assertEqual(a, self.signature("phpunit", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")

    def test_rspec_real_output_failed_expectation_is_named(self):
        # rspec on GitHub's ubuntu runner (version not printed in the capture)
        scope = InputScope(RUNNER_ROOT, names=["stack_spec.rb", "stack.rb"])
        a = self.signature("rspec", "a.txt", scope)
        self.assertIn("Stack pops in LIFO order", a)
        self.assertIn("expected: [N, N, N] got: [N, N, N]", a)
        self.assertEqual(a, self.signature("rspec", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")

    def test_maven_real_output_failed_assertion_is_named(self):
        # maven + JUnit Jupiter (surefire 3.2.5 in the capture) on GitHub's ubuntu runner
        scope = InputScope(RUNNER_ROOT, names=["TextTest.java", "Text.java"])
        a = self.signature("maven", "a.txt", scope)
        self.assertIn("TextTest.countsVowels: expected: <N> but was: <N>", a)
        self.assertEqual(a, self.signature("maven", "a2.txt", scope),
                         "the derived capture (another runner folder, +3 lines)")


if __name__ == "__main__":
    unittest.main()
