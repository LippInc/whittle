"""Hand-made cases for two misreads of real tool output (the real captures are in test_captured.py): a sanitizer's
report, whose access line (`WRITE of size 4`) and program frame were lost behind its first line, and MSBuild's project
path, which was read into every diagnostic's message.

Run from the repository root with only the standard library:   python -m unittest tests.test_misreads -v
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.fingerprint import signature, strict  # noqa: E402
from whittlelib.output import InputScope  # noqa: E402

SCOPE = InputScope('/tmp/wcap', names=['input.c'])

ASAN = ('=================================================================\n'
        '==1611442==ERROR: AddressSanitizer: {kind} on address 0x502000000028 at pc 0x56eaee9c4286 bp 0x7ffc sp 0x7ffd\n'
        '{access} of size {size} at 0x502000000028 thread T0\n'
        '    #0 0x56eaee9c4285 in {func} /tmp/wcap/gcc-asan/a/input.c:{line}\n'
        '    #1 0x7c16b6c2a1c9 in __libc_start_call_main ../sysdeps/nptl/libc_start_call_main.h:58\n'
        '    #2 0x7c16b6c2a28a in __libc_start_main_impl ../csu/libc-start.c:360\n'
        '    #3 0x56eaee9c4104 in _start (/tmp/wcap/gcc-asan/a/prog+0x1104) (BuildId: 0b6a675b40a42b967146472da16590b77fa50eaf)\n'
        '\n'
        '0x502000000028 is located 8 bytes after 16-byte region [0x502000000010,0x502000000020)\n'
        'allocated by thread T0 here:\n'
        '    #0 0x7c16b70fd9c7 in malloc ../../../../src/libsanitizer/asan/asan_malloc_linux.cpp:69\n'
        '    #1 0x56eaee9c41de in alloc_cells /tmp/wcap/gcc-asan/a/input.c:4\n'
        '\n'
        'SUMMARY: AddressSanitizer: {kind} /tmp/wcap/gcc-asan/a/input.c:{line} in {func}\n'
        '==1611442==ABORTING\n')


def asan(kind='heap-buffer-overflow', access='WRITE', size=4, func='main', line=6):
    return ASAN.format(kind=kind, access=access, size=size, func=func, line=line)


class SanitizerTest(unittest.TestCase):
    def test_a_write_and_a_read_are_two_failures(self):
        write, read = signature(asan(access='WRITE'), SCOPE), signature(asan(access='READ'), SCOPE)
        self.assertEqual(write, 'AddressSanitizer: heap-buffer-overflow WRITE of size N in main')
        self.assertEqual(read, 'AddressSanitizer: heap-buffer-overflow READ of size N in main')
        self.assertNotEqual(strict(asan(access='WRITE'), 'int x;', SCOPE), strict(asan(access='READ'), 'int x;', SCOPE))

    def test_addresses_pid_size_and_the_line_of_the_input_do_not_split_a_failure(self):
        a = asan()
        other = asan(size=8, line=9).replace('0x502000000028', '0x60300000ffa8').replace('==1611442==', '==7==') \
                                    .replace('0x56eaee9c4285', '0x1').replace('/gcc-asan/a/', '/gcc-asan/a2/sub/')
        self.assertEqual(signature(a, SCOPE), signature(other, SCOPE))

    def test_the_bug_and_the_innermost_function_of_the_program_name_the_failure(self):
        base = signature(asan(), SCOPE)
        for kind in ('stack-buffer-overflow', 'heap-use-after-free', 'global-buffer-overflow', 'stack-use-after-scope'):
            self.assertEqual(signature(asan(kind=kind), SCOPE), f'AddressSanitizer: {kind} WRITE of size N in main')
            self.assertNotEqual(signature(asan(kind=kind), SCOPE), base)
        self.assertEqual(signature(asan(func='poke'), SCOPE), 'AddressSanitizer: heap-buffer-overflow WRITE of size N in poke')

    def test_the_sanitizers_own_frames_and_the_c_library_are_not_the_programs(self):
        # memcpy's interceptor is frame 0 of a copy past the end, and operator delete's of a double delete
        copy = asan().replace('in main /tmp/wcap/gcc-asan/a/input.c:6',
                              'in memcpy ../../../../src/libsanitizer/sanitizer_common/sanitizer_common_interceptors_memintrinsics.inc:115\n'
                              '    #1 0x56eaee9c4286 in fill /tmp/wcap/gcc-asan/a/input.c:6')
        self.assertTrue(signature(copy, SCOPE).endswith('WRITE of size N in fill'), signature(copy, SCOPE))
        free = ('==9==ERROR: AddressSanitizer: attempting double-free on 0x502000000010 in thread T0:\n'
                '    #0 0x73494b8ff5e8 in operator delete(void*, unsigned long) ../../../../src/libsanitizer/asan/asan_new_delete.cpp:164\n'
                '    #1 0x5c3e157901ee in std::vector<int, std::allocator<int> >::pop_back() /usr/include/c++/13/bits/stl_vector.h:1230\n'
                '    #2 0x5c3e157901ef in Cache::drop(int) /tmp/wcap/gcc-asan/a/input.c:12\n'
                '    #3 0x73494b02a1c9 in __libc_start_call_main ../sysdeps/nptl/libc_start_call_main.h:58\n')
        self.assertEqual(signature(free, SCOPE), 'AddressSanitizer: attempting double-free in Cache::drop(int)')

    def test_a_report_with_no_access_line_or_no_frames_is_still_named(self):
        free = ('==9==ERROR: AddressSanitizer: attempting double-free on 0x502000000010 in thread T0:\n'
                '    #0 0x76c647cfc4d8 in free ../../../../src/libsanitizer/asan/asan_malloc_linux.cpp:52\n'
                '    #1 0x5dffd01441da in main /tmp/wcap/gcc-asan/a/input.c:2\n')
        self.assertEqual(signature(free, SCOPE), 'AddressSanitizer: attempting double-free in main')
        bare = '==9==ERROR: AddressSanitizer: heap-use-after-free on address 0x502000000014 at pc 0x1 bp 0x2 sp 0x3\n'
        self.assertEqual(signature(bare, SCOPE), 'AddressSanitizer: heap-use-after-free')
        mismatch = '==9==ERROR: AddressSanitizer: alloc-dealloc-mismatch (malloc vs operator delete) on 0x502000000010\n'
        self.assertEqual(signature(mismatch, SCOPE), 'AddressSanitizer: alloc-dealloc-mismatch (malloc vs operator delete)')

    def test_a_segv_keeps_what_the_signal_says(self):
        segv = ('AddressSanitizer:DEADLYSIGNAL\n=================================================================\n'
                '==1656032==ERROR: AddressSanitizer: SEGV on unknown address 0x000000000000 (pc 0x62366ba271d8 bp 0x7fff sp 0x7ffe T0)\n'
                '==1656032==The signal is caused by a {} memory access.\n'
                '==1656032==Hint: address points to the zero page.\n'
                '    #0 0x62366ba271d8 in main /tmp/wcap/gcc-asan/a/input.c:1\n')
        self.assertEqual(signature(segv.format('WRITE'), SCOPE), 'AddressSanitizer: SEGV WRITE memory access in main')
        self.assertNotEqual(signature(segv.format('WRITE'), SCOPE), signature(segv.format('READ'), SCOPE))

    def test_a_leak_and_an_uninitialised_read_are_read_too(self):
        leak = ('\n=================================================================\n'
                '==1656014==ERROR: LeakSanitizer: detected memory leaks\n\n'
                'Direct leak of 7 byte(s) in 1 object(s) allocated from:\n'
                '    #0 0x74f56b2fd9c7 in malloc ../../../../src/libsanitizer/asan/asan_malloc_linux.cpp:69\n'
                '    #1 0x582f872b819e in make_node /tmp/wcap/gcc-asan/a/input.c:2\n')
        self.assertEqual(signature(leak, SCOPE), 'LeakSanitizer: detected memory leaks Direct leak in make_node')
        self.assertEqual(signature(leak, SCOPE), signature(leak.replace('7 byte', '70 byte').replace('1656014', '5'), SCOPE))
        self.assertNotEqual(signature(leak, SCOPE), signature(leak.replace('make_node', 'make_list'), SCOPE))
        msan = ('==1657119==WARNING: MemorySanitizer: use-of-uninitialized-value\n'
                '    #0 0x5c76040593c1 in main /tmp/wcap/msan/input.c:2:28\n')
        self.assertEqual(signature(msan, SCOPE), 'MemorySanitizer: use-of-uninitialized-value in main')

    def test_a_frame_outside_the_input_keeps_its_line_and_a_windows_path_with_spaces_is_read(self):
        scope = InputScope('/tmp/wcap', names=['other.c'])
        other = asan(func='lookup').replace('/tmp/wcap/gcc-asan/a/input.c:6', '/src/lib/table.c:41')
        self.assertIn('in lookup (table.c:41)', signature(other, scope))
        win = ('==9==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1 at pc 0x2 bp 0x3 sp 0x4\n'
               'READ of size 4 at 0x1 thread T0\n'
               '    #0 0x7ff6 in Table::get(int) C:\\Users\\a b\\my proj\\table.cpp:61\n'
               '    #1 0x7ff7 (C:\\Windows\\System32\\KERNEL32.DLL+0x1)\n')
        self.assertEqual(signature(win, scope), 'AddressSanitizer: heap-buffer-overflow READ of size N in Table::get(int) (table.cpp:61)')

    def test_a_tool_that_prints_no_report_is_not_misread(self):
        self.assertEqual(signature('main.c:3: error: AddressSanitizer is not installed\n', SCOPE),
                         'error: AddressSanitizer is not installed')
        self.assertEqual(signature('AddressSanitizer: out of memory\n', SCOPE), 'AddressSanitizer: out of memory')

    def test_a_long_run_of_blanks_in_a_stack_line_is_read_quickly(self):
        # one regex for the whole stack line went back and forth over the blanks: 64 KB took 79 s
        for blanks in (' ' * 65536, ' \t' * 32768, ' (' * 32768):
            text = asan().replace('in main /tmp/wcap', f'in main{blanks}z /tmp/wcap', 1)
            start = time.process_time()
            self.assertTrue(signature(text, SCOPE).startswith('AddressSanitizer: heap-buffer-overflow WRITE of size N'))
            self.assertLess(time.process_time() - start, 5)


MSBUILD = ("{place}: error CS0103: The name 'totals' does not exist in the current context [{project}]\n"
           '\nBuild FAILED.\n')


def msbuild(project='C:\\src\\app\\app.csproj', place='C:\\src\\app\\input.cs(6,31)'):
    return MSBUILD.format(project=project, place=place)


class MSBuildTest(unittest.TestCase):
    scope = InputScope('C:/tmp/run', names=['input.cs'])

    def test_the_project_folder_is_not_part_of_the_message(self):
        a = signature(msbuild(), self.scope)
        self.assertEqual(a, "error CS0103: The name 'totals' does not exist in the current context [app.csproj]")
        self.assertEqual(a, signature(msbuild('C:\\src\\deeper\\one\\app.csproj', 'C:\\src\\deeper\\one\\input.cs(9,31)'), self.scope))
        self.assertEqual(a, signature(msbuild('/home/u/app/app.csproj', '/home/u/app/input.cs(6,31)'), self.scope))
        self.assertEqual(strict(msbuild(), 'x', self.scope), strict(msbuild('D:\\a\\b\\app.csproj'), 'x', self.scope))

    def test_another_project_or_another_error_is_another_failure(self):
        self.assertNotEqual(signature(msbuild(), self.scope), signature(msbuild('C:\\src\\app\\other.csproj'), self.scope))
        self.assertNotEqual(signature(msbuild(), self.scope),
                            signature(msbuild().replace('CS0103', 'CS0029'), self.scope))

    def test_a_project_path_with_spaces_and_a_target_framework(self):
        spaced = msbuild('C:\\My Projects\\app one\\app two.csproj')
        self.assertEqual(signature(spaced, self.scope),
                         "error CS0103: The name 'totals' does not exist in the current context [app two.csproj]")
        for_net = msbuild('C:\\My Projects\\app one\\app two.csproj::TargetFramework=net8.0')
        self.assertEqual(signature(for_net, self.scope), signature(spaced, self.scope))
        self.assertEqual(signature(msbuild('C:\\x\\App.VBPROJ'), self.scope).rsplit('[', 1)[1], 'App.VBPROJ]')

    def test_a_line_with_no_project_reads_as_it_did(self):
        plain = "input.cs(6,31): error CS0103: The name 'totals' does not exist in the current context\n"
        self.assertEqual(signature(plain, self.scope), "error CS0103: The name 'totals' does not exist in the current context")
        other = "input.cs(6,31): error CS1002: ; expected [see the docs]\n"  # a bracket that is no project stays
        self.assertEqual(signature(other, self.scope), 'error CS1002: ; expected [see the docs]')
        self.assertEqual(signature("input.cs(6,31): error CS1002: ; expected [a.csproj] more\n", self.scope),
                         'error CS1002: ; expected [a.csproj] more')

    def test_msbuilds_other_error_forms_end_the_same_way(self):
        csc = "CSC : error CS5001: Program does not contain a static 'Main' method [{}]\n"
        self.assertEqual(signature(csc.format('C:\\a\\app.csproj'), self.scope),
                         signature(csc.format('C:\\a\\b\\c\\app.csproj'), self.scope))
        self.assertTrue(signature(csc.format('C:\\a\\app.csproj'), self.scope).endswith('[app.csproj]'))
        nuget = 'C:\\a\\app.csproj : error NU1101: Unable to find package Foo. No packages exist with this id [C:\\a\\app.csproj]\n'
        self.assertEqual(signature(nuget, self.scope), signature(nuget.replace('C:\\a', 'D:\\x\\y'), self.scope))

    def test_a_long_line_of_brackets_is_read_quickly(self):
        start = time.process_time()
        signature('input.cs(1,1): error CS1002: ' + ' [a' * 60000 + '\n', self.scope)
        signature('input.cs(1,1): error CS1002: ; ' + ' ' * 130000 + '\n', self.scope)
        self.assertLess(time.process_time() - start, 5)


if __name__ == '__main__':
    unittest.main()
