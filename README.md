# whittle

[![tests](https://github.com/LippInc/whittle/actions/workflows/tests.yml/badge.svg)](https://github.com/LippInc/whittle/actions/workflows/tests.yml) CI runs the tests on Linux, macOS and Windows.

**Find the smallest thing that still breaks it.** Give whittle something that fails and the command that shows the
failure. It hands back the smallest piece that still fails *the same way*, and checks that before it says so.

**Discipline: Precision.** One command runs the tests: `python3 -m unittest discover -s tests` (Python 3.9+,
standard library only, nothing to install). It takes many minutes, not seconds: its tests start real processes
(kills, Ctrl-C, timeouts, a busy machine); the measured time is under [Tests](#tests). Every edge case whittle handles
names its test ([Edge cases](#edge-cases-and-the-test-behind-each)); what it does not handle is under [Limits](#limits).

A real regression, pytest [#15412](https://github.com/pytest-dev/pytest/issues/15412): `pytest.approx` started
raising `TypeError` for a list holding `None`. `git bisect` stops at a commit that adds 159 lines and removes 49 in 2
files. Given that commit and the upstream regression test, whittle names the lines that cause it:

<!-- run pytest -->
```
$ python3 tests/real/run_15412.py ../pytest-15412
...
$ python whittle.py diff 'c95e8a759fda80e97097d4776cfca2bfab9f9c77^' c95e8a759fda80e97097d4776cfca2bfab9f9c77 -- python tests/real/check_15412.py
target: exit 1: TypeError: expected value must support abs(...) when relative tolerance is used, got NoneType testing/test_issue_15412.py::test_mixed_nonnumeric_with_explicit_rel  (BAD fails this way 3/3; GOOD: pass)
15 of 186 changes cause it (228 runs):
  src/_pytest/python_api.py:19
    + from typing import SupportsAbs
  src/_pytest/python_api.py:433
    +     def __init__(
    +         self,
    +         expected: ExpectedT,
    +         rel: float | Decimal | timedelta | None,
    +         abs: float | Decimal | timedelta | None,
    +         nan_ok: bool,
    +     ) -> None:
    +         if rel is not None:
    +             if not isinstance(expected, SupportsAbs):
    +                 raise TypeError(
    +                     f"expected value must support abs(...) when relative tolerance is used, "
    +                     f"got {type(expected).__name__}"
    +                 )
    +         super().__init__(expected, rel=rel, abs=abs, nan_ok=nan_ok)
verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3
so reverting just these ends this failure
[268.0 s, exit 0]
```
<!-- end pytest -->

`shrink` cuts a crashing input to the bytes that still crash it; `diff` names the changes that break a good config,
environment or code version; `check` tells whether a failure is stable.

## Try it in five minutes

```
git clone https://github.com/LippInc/whittle && cd whittle
python3 -m unittest discover -s tests                            # the test suite (many minutes)
```

A price list with one bad price (`"1,50 EUR"`) crashes a script that totals it; whittle shrinks the list to the
smallest one that crashes it the same way. An empty price crashes with another message (`''` for `'1,50'`), so
whittle searches again and keeps a comma:

<!-- run prices -->
```
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/price.py {}
target: exit 1: ValueError: could not convert string to float: <str> in parse_price  (the same in 3/3 runs)
56,555 bytes -> 24 bytes (0.0424 %) in 376 runs; saved to tests\fixtures\prices.whittled.json
verified: fails as the target in 3/3 runs
---
{"items":[{"price":""}]}
[8.6 s, exit 0]
```
<!-- end prices -->

A test that fails only sometimes: `check` lists every way it ended (exit 1 if more than one):

<!-- run check -->
```
$ python3 whittle.py check --runs 12 -- python3 tests/fixtures/flaky.py counter.txt
    4x  exit 1: KeyError: 'session' in <module>  (0.16-0.18 s)
    4x  exit 1: TimeoutError: upstream slow in <module>  (0.11-0.17 s)
    4x  pass  (0.07-0.11 s)
[0.4 s, exit 1]
```
<!-- end check -->

## Three real failures

**A regression in pytest** (above): the full run is in [docs/runs/pytest.txt](docs/runs/pytest.txt).

**A crash in Python's email package**: a synthetic mailing-list archive with two real CPython bugs planted ([gh-159621](https://github.com/python/cpython/issues/159621),
[gh-151857](https://github.com/python/cpython/issues/151857)). whittle keeps the first; `--any-failure` drifts to an
empty file:

<!-- run mailbox -->
```
$ python3 tests/fixtures/make_mailbox.py list.mbox

[0.1 s, exit 0]
$ python3 whittle.py shrink list.mbox -- python3 tests/fixtures/mailstats.py {}
target: exit 1: IndexError: list index out of range in startswith_fws  (the same in 3/3 runs)
1,163,446 bytes -> 87 bytes (0.00748 %) in 437 runs; saved to list.whittled.mbox
verified: fails as the target in 3/3 runs
---
From 
To:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa@example.com,()b@example.com
[16.3 s, exit 0]
$ python3 whittle.py shrink list.mbox --any-failure -- python3 tests/fixtures/mailstats.py {}
target: failure  (the same in 3/3 runs)
1,163,446 bytes -> 0 bytes (0 %) in 9 runs; saved to list.whittled.mbox (replacing the file that was there)
verified: fails as the target in 3/3 runs
an empty input fails the same way, so this failure does not depend on the input
---
[2.6 s, exit 0]
```
<!-- end mailbox -->

**A test that passes in the terminal and fails in a git hook**: git exports variables to a pre-commit hook; one
points the test's `git add` at the outer commit's index. whittle compares the two environments:

<!-- run hook -->
```
$ python3 tests/real/hook_env.py
$ git commit -a  (the outer commit, in the scratch repository)
error: invalid object 100644 ce013625030ba8dba906f756967f9e9ca394464a for 'a.txt'
error: Error building trees
$ whittle diff terminal.env hook.env --env -j 1 -- python3 tests/fixtures/git_commit.py  (in the hook)
target: exit 1: CalledProcessError: Command '['git', <str>, <str>, <str>, <str>, <str>, <str>, 'commit', <str>, <str>, 'first']' returned non-zero exit stat... in run  (BAD fails this way 3/3; GOOD: pass)
1 of 12 changes cause it (11 runs):
  GIT_INDEX_FILE: (unset) -> ~/AppData/Local/Temp/tmp9ilgpm_h/repo/.git/index.lock
verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3
so reverting just these ends this failure
[4.4 s, exit 0]
```
<!-- end hook -->

## How it works

whittle is delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing Input", 2002).
`whittle.py` runs the package `whittlelib/`; every mode uses the steps below. `shrink.py` adds its units (indentation
blocks, lines, brackets, comma items, clauses, tokens, bytes of long words) and tidies the commas a removal leaves.
`diff.py` tries GOOD plus some of BAD's changes (files, hunks, blocks, lines; variables with `--env`) and checks
BAD without the answer. `check.py` searches nothing: it counts how `--runs` runs end.

1. **Trust the failure first** (`checking.py`). The failing case runs `--runs` times (default 3); passing or flaky cases stop here.
   Later runs time out at three times the slowest, plus a second.
2. **Name the failure** (`scope.py`, `traces.py`, `errors.py`, `suites.py`, `masking.py`, `fingerprint.py`). A fingerprint is how the run ended (exit code, signal or timeout) plus what survives input
   changes: for test runners, every failing test and its failure; else the exception (any name; the languages in the table below), its message
   (all lines, 120 characters), cause and innermost frame (program lines kept; input lines masked); else a compiler's
   first error (coded or plain `error:`) and notes. Paths, numbers (not exit statuses), ids, quoted values (not keys,
   short names or missing keys of any length), addresses and times are masked. Weak fallbacks (exit code, summary or
   last line only) say so on `target:` and `verified:`.
3. **Search** (`search.py`, `rounds.py`; runs: `runner.py`, `workspace.py`, `processes.py`). Units (blocks, lines,
   tokens, changes, variables) split into chunks; chunks and complements are tried; a matching candidate becomes
   the new set, else chunks halve to single units. Rounds go from coarse to fine; in `shrink` the last two repeat
   until no one token, and no one byte of a long run, can go. At `10` units or fewer, pairs are tried too (a rename
   and its import go together). A line under the verdict counts the candidates that failed another way and were not
   taken.
4. **Check, strictly** (`checking.py`). An answer is `verified` only if every check run fails as the target did.
   Its fingerprint and its *whole* error must match: up to 2,000 characters, with paths, ids and numbers masked, and
   copies of the input matching the original's.
   Every line it prints must be one the original printed (source copies, warnings, passing tests, progress, explain
   footers and bracket layout aside). It may name no new `file:line` outside the input, and it must keep the first error.
   In `shrink`, its error must also say the original's numbers (`got 0` is not `got 1005`). A place in the input
   (`line 21`, `rows[1]`), a time, a number the original's own runs differ in, or one inside copied input may differ.
   Otherwise whittle shows the difference and searches again; if `--max-runs` runs out there, it says what was set
   aside and does not call the input verified. An answer that still differs, or is flaky, is NOT verified (exit 1).
   If BAD minus a diff's answer fails another way, whittle prints how and prefers a clean revert.
5. **Where it runs** (`places.py`). The original and the saved answer run where they are, from the start folder;
   candidates run as copies, else beside the original (`app.py` -> `aw1.py`). If both fail otherwise, whittle stops
   before the search, unless `--in-place` lets candidates go in the original's place (the original kept as
   `FILE.whittle-backup`, put back at the end, on Ctrl-C, SIGHUP or a closed console window, else at the next start).
   The answer is `FILE.whittled.EXT`, or `STEM_whittled.EXT` beside the original when a tool cannot import the first.
   Nothing is reset between runs: each sees what earlier runs left, as yours do. whittle removes only its own files
   (candidates, backup, its candidates' bytecode) and writes back only the input: a command that changes or deletes
   it gets the original bytes before each run (an odd leftover kept as `FILE.whittle-left`), and an input that may
   hold your edit is left as it is, the original beside it. Files the runs made or rewrote stay as left, and are named.

## Decisions

- **Same failure, not the same words.** On pytest, `--match 'must support abs'` names the one line holding those words, not the 15 that raise the error ([run](docs/runs/pytest.txt)); any non-zero exit drifts to the mailbox's easiest bug. whittle compares fingerprints.
- **Blocks before lines.** A block is a line, the deeper lines under it and its closer, so a function or a JSON object goes in one step.
- **No shell.** Words after `--` run as given; `{}` becomes the candidate's path.

## Edge cases, and the test behind each

`tests/test_readme.py` checks that every row names a real test. Tools in *italics* are checked only against
hand-written samples of their output; the others are also read from real captured output (`tests/fixtures/captured/`,
or pasted into a test), and Python, pytest, node, java and jq also run for real where installed. Held-out tries, by
other models on cases whittle's builders never saw, ended {{HELDOUT}} (right / refused / wrong but called verified).

Input | What whittle does | Test
---|---|---
**Empty** | |
an empty input, or one that passes | refused: nothing to find | `test_empty_input`, `test_input_that_does_not_fail`
a failure needing none of the input | the empty input, said | `test_empty_set_is_interesting`, `test_a_failure_that_needs_no_input_says_so`
a missing input or program; a device (`/dev/null`) or empty name; a folder for `shrink` or `diff --env`; a revision git cannot read, or no git | one sentence (with git's reason) | `test_missing_input`, `test_command_not_found`, `test_a_device_or_an_empty_name_is_one_sentence`, `test_shrinking_a_folder_says_to_use_diff`, `test_an_env_dump_that_is_a_folder_is_one_sentence`, `test_a_revision_with_no_git_installed_is_one_sentence`, `test_a_revision_git_cannot_read_says_why`
an empty first commit | an empty tree | `test_an_empty_revision_is_an_empty_tree`
**Malformed** | |
raw bytes, invalid UTF-8, CRLF, no final newline | kept byte for byte, on screen too; line-end changes shown quoted | `test_raw_bytes_survive_byte_exact`, `test_crlf_and_no_final_newline_are_kept_byte_exact`, `test_the_answer_on_screen_keeps_its_line_ends`, `test_a_change_in_line_ends_only_is_shown_quoted`
JSON left with a dangling comma | commas go with their items or are tidied (not in strings); the bare removal is tried too | `test_shrink_keeps_the_real_bug`, `test_commas_the_file_has_itself_are_kept`, `test_a_removal_that_fails_only_with_its_comma`, `test_json_trailing_commas_shrink_even_when_strings_hold_commas`, `test_item_rounds_split_comma_items_and_empty_brackets`
environment dumps in UTF-16, with a BOM, multi-line values (`env -0`), a NUL, or empty | read as they are; NUL or empty: one sentence | `test_env_dumps_in_utf16_or_with_a_bom`, `test_an_env_dump_with_no_variables_is_one_sentence`, `test_a_nul_byte_in_an_env_dump_is_one_sentence`, `test_diff_environments_read_from_env_0`, `test_a_value_of_an_env_0_dump_keeps_its_cr_lf`
a file in GOOD that is a folder in BAD, and back | both changes named; a tree needing both never runs | `test_a_file_that_becomes_a_folder_and_back`
names differing only in case | where case is ignored: never both in one run; a revision holding both refused | `test_names_that_differ_only_in_case`, `test_a_revision_holding_two_names_that_differ_only_in_case`
a git revision starting with `-`, or holding `..`, `\`, a drive, or (on Windows) `NUL`, `a:b`, `.GIT`, `GIT~1` | refused before any write | `test_revision_starting_with_a_dash_is_refused`, `test_revision_with_paths_outside_its_tree_is_refused`, `test_a_name_with_a_backslash_is_refused_on_windows`, `test_names_windows_cannot_write_are_refused`, `test_git_dir_names_are_refused_on_windows`, `test_a_revision_holding_dot_git_or_short_name_is_refused_on_windows`, `test_a_device_path_on_another_drive_is_refused_on_windows`
a revision with export-ignore or export-subst files, symlinks, submodules | read as committed; links and submodules skipped | `test_a_revision_is_read_as_committed`, `test_a_revision_skips_links_and_submodules`
a folder holding a looping or broken link, a pipe, an unreadable subfolder | links and pipes skipped, said; unreadable: one sentence | `test_a_link_to_a_folder_is_not_entered`, `test_links_and_pipes_a_tree_holds_are_said_to_be_skipped`, `test_an_unreadable_subfolder_is_one_sentence`
a bad, empty, huge or runaway (`(a+)+b`) `--match` pattern | one sentence (runaway: after `10` s; Ctrl-C or a kill stops it) | `test_bad_match_patterns_are_one_sentence`, `test_a_runaway_match_pattern_is_one_sentence`, `test_ctrl_c_stops_a_runaway_match_pattern`, `test_a_killed_whittle_leaves_no_search_behind`
`--match` with `^` or `$` on CRLF output; a pattern that misses | `^` and `$` match per line; a miss is said | `test_match_handles_crlf_and_multiline_anchors`, `test_match_anchors_work_with_crlf_and_no_match_says_so`
a folder, read-only file or pipe where the answer goes | one sentence before the search | `test_an_answer_path_in_the_way_stops_before_the_search`, `test_an_answer_path_that_is_a_pipe_stops_before_the_search`
a Hidden, System, unwritable or name-sensitive (`javac`) answer file | Hidden or System: overwritten; name-sensitive: `STEM.whittled/FILE`; unwritable: printed with the reason, exit 1 | `test_a_hidden_or_system_answer_file_is_overwritten_on_windows`, `test_an_unwritable_answer_file_still_prints_the_answer`, `test_write_file_overwrites_hidden_and_truncates`, `test_shrink_prints_answer_when_saving_fails`, `test_saved_answer_is_verified_and_keeps_original_name_when_tool_needs_it`
a `--timeout` too short for the program to start | says to raise it | `test_a_failure_that_needs_no_input_says_so`, `test_a_timeout_too_short_for_a_diff_says_to_raise_it`
no `--`, wrong inputs, 0, negatives, `nan`, `inf`, `--timeout` past 11 days, `--runs` past 100,000, `-j` past 256, an option the mode ignores | usage naming the option, exit 2 | `test_usage_errors`, `test_a_bad_number_names_its_option`
stdout closed (`>&-`) | runs; no traceback | `test_a_closed_stdout_is_no_traceback`
**Huge** | |
a 20 MB file; a culprit inside a 1 MB word or 100 KB of blanks | the culprit; long messages cost no time | `test_a_20_mb_file_shrinks_to_its_one_bad_token`, `test_a_big_input_and_a_long_message_stay_quick`, `test_a_culprit_inside_a_long_word_shrinks_to_itself`, `test_a_culprit_inside_one_long_word_of_letters`, `test_a_culprit_inside_a_long_run_of_blanks`, `test_a_word_of_a_megabyte_is_cut_into_pieces_first`, `test_the_cache_of_searched_pieces_stays_bounded_and_right`
megabytes of output (cut inside a UTF-8 character too), long runs of blanks | read in linear time (how much: Limits) | `test_a_utf8_output_cut_inside_a_character_is_still_utf8`, `test_a_long_run_of_blanks_takes_no_time`, `test_an_error_after_a_flood_is_seen_in_bounded_time`, `test_an_error_on_stderr_survives_a_flood_on_stdout`, `test_an_error_before_a_long_dump_on_the_same_stream_is_seen`, `test_match_sees_a_needle_before_a_long_log`
a message quoting a long input (`'`, `\"`, `‘’`, backticks, Windows' code page) | the culprit (unquoted: Limits) | `test_an_exception_that_echoes_a_long_input_still_shrinks`, `test_a_quoted_input_shrinks_to_its_culprit`, `test_same_lets_a_long_quoted_value_shrink`, `test_curly_quotes_and_backticks_are_quoted_values`, `test_output_in_the_windows_code_page_is_read`, `test_an_unquoted_echo_of_the_input_is_not_searched_again`, `test_mask_handles_escaped_quotes_in_quoted_values`, `test_an_escaped_quote_inside_a_quoted_input_still_shrinks`, `test_an_input_quoted_through_json_escapes_is_one_quoted_value`
an input nothing can be removed from | kept whole (100 %), in flat memory | `test_nothing_to_remove_reads_100_percent`, `test_search_stays_small_when_nothing_can_go`
a tree of many files | fewer runs at once | `test_a_large_tree_gets_fewer_parallel_runs`, `test_a_small_good_against_a_large_bad_gets_fewer_parallel_runs`
hundreds of files moved (`src/` to `lib/`); long files with few changes | renames paired (git's 50 % rule); both in seconds | `test_a_folder_rename_pairs_quickly`, `test_a_long_file_diffs_quickly`
a long search | a progress line, on a terminal only | `test_a_terminal_gets_one_line_that_is_cleared_at_the_end`, `test_a_log_or_a_pipe_gets_nothing`
**Ambiguous** | |
a flaky failure | refused; `check` lists each outcome; an answer that does not fail again: NOT verified | `test_flaky_input_is_refused`, `test_check_lists_every_outcome`, `test_an_answer_that_does_not_fail_again_is_not_verified`
GOOD equal to BAD, or failing the same way; a file against a folder; a name that is both a path and a revision | refused | `test_good_equal_to_bad`, `test_good_fails_too`, `test_a_file_against_a_tree_is_refused`
two bugs in one input | the one given (`--any-failure` drifts to the easier) | `test_mailbox_keeps_the_stdlib_bug_and_any_failure_drifts`, `test_any_failure_drifts_to_an_easier_bug`
one exception for two keys (`'col1'`, `'žanr'`) | two failures (a missing key at any length) | `test_a_different_key_is_a_different_failure`, `test_a_key_with_a_dash_a_dot_or_a_digit_is_a_different_failure_too`, `test_keys_differing_only_in_digits_are_different_failures`, `test_keys_with_spaces_are_different_failures`, `test_keys_with_spaces_and_digits_are_different_failures`, `test_mask_keeps_spaced_keys_with_digits`, `test_brackets_split_single_line_groups`, `test_mask_keeps_keys_in_any_script`, `test_missing_keys_keep_their_full_key_in_every_language`, `test_missing_key_of_any_length_stays_intact_when_shrinking`
paths, numbers, ids, times that change between runs; colour codes | one failure | `test_same_failure_with_different_paths_numbers_and_times`, `test_paths_numbers_addresses_and_ids_do_not_split_a_failure`, `test_colour_codes_are_not_part_of_it`, `test_ids_without_0x_do_not_split_a_failure`, `test_an_id_in_a_message_does_not_stall_a_shrink`, `test_relative_paths_that_change_first_folder_stay_one_failure`, `test_relative_paths_that_change_between_runs_still_shrink`, `test_paths_holding_volatile_ids_collapse_to_one_path`
output holding the mask's own tags (`<\x00>`) | kept intact | `test_mask_keeps_stray_nul_tags_in_the_input`, `test_mask_keeps_a_stray_slot_tag_in_the_input`
backslash escapes (`\777`, `\x81`) | kept, not masked as paths | `test_mask_keeps_backslash_escapes_and_masks_real_paths`, `test_backslash_escapes_are_not_masked_as_paths`, `test_mask_keeps_octal_consecutive_and_punctuation_escapes`, `test_octal_and_consecutive_escapes_keep_their_bug`, `test_an_escape_before_a_path_keeps_two_failures_apart`
compilers and linters (clang, gcc, mypy, rustc, cargo, javac, tsc, csc, MSBuild, *ESLint*, *ghc*, *Elm*, *webpack*, esbuild, *bun*, jq, flake8, pylint); linkers (*GNU ld*, *Apple ld*, *MSVC link*); *make* and *collect2* driver lines | the first error and its details; never a count or a driver's line (alone: a weak target, said) | `test_compiler_diagnostic_takes_the_first_error_without_location`, `test_compiler_output_keeps_the_real_error_instead_of_the_summary`, `test_what_a_compiler_prints_under_its_error_counts`, `test_a_rustc_error_keeps_what_it_prints_under_it`, `test_a_count_of_errors_is_not_the_error`, `test_a_linter_keeps_its_error_not_its_count`, `test_a_linter_takes_the_first_error_without_its_place`, `test_a_linter_with_two_errors_keeps_the_first`, `test_compiler_first_error_counts_without_a_code`, `test_compiler_shrink_rejects_a_new_plain_error_before_the_target`, `test_a_compiler_error_with_its_message_under_its_header_is_the_first`, `test_a_drivers_line_over_the_error_is_not_the_error`, `test_first_error_holds_for_every_error_report_shape`, `test_bun_build_first_error_bun_test_no_echoed_source_and_jq_line_number`, `test_compiler_detail_lines_and_missing_symbol_decide`, `test_a_linkers_first_error_is_the_target_not_the_drivers_last_line`, `test_a_drivers_line_alone_is_a_weak_target`, `test_node_launcher_exception_does_not_hide_esbuild_diagnostic`
the answer's name in other spellings (module, class), or a run folder in paths and test ids | read as the input's; real names stay apart; work-folder failures refused | `test_the_inputs_saved_name_in_any_spelling_is_no_new_line_and_a_new_one_still_is`, `test_saved_module_stem_verifies_and_new_module_fails`, `test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart`, `test_test_file_with_run_folder_in_nodeids_shrinks_and_verifies`, `test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched`, `test_work_folder_failure_is_refused_before_searching`
interleaved `INFO` logs (JUL, Go, Rust, JSON); a random token, a set in random order, asyncio's `Task-N` | info logs dropped; the rest match across runs | `test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay`, `test_interleaved_info_logs_shrink_deterministically`, `test_random_token_with_echo_and_reordered_set_both_shrink_and_verify`, `test_asyncio_task_number_and_reordered_set_match_in_lines_and_mask`, `test_asyncio_task_shrinks_and_single_line_json_drops_unused_fields`
test runners (unittest, pytest, node, *cargo*, jest, *vitest*, *mocha*, go, rspec, *dotnet*, JUnit, Maven, *Gradle*, PHPUnit) | every failing test and its failure; an answer needs only the first | `test_test_runners_name_every_failing_test_and_its_failure`, `test_test_runner_shrink_keeps_the_first_failing_test_and_its_error`, `test_one_failing_test_is_the_target_and_the_others_may_go`
exceptions of any name in Python, JavaScript, Java, *C#*, *PHP*, *Elixir*; *aggregates* (`ExceptionGroup`, `AggregateError`); *a thread's error*; Rust panics; valgrind; *deep recursion* | the exception and its message (not a log line or later output), each inner error, the panic's place, memcheck's error, the recursing frame | `test_an_exception_of_any_name_keeps_its_message`, `test_an_indented_log_line_is_not_a_stack_frame`, `test_what_python_prints_after_its_message_is_not_part_of_it`, `test_java_and_node_exceptions_keep_their_messages`, `test_other_languages_and_tools_keep_their_message`, `test_a_custom_exception_keeps_its_bug`, `test_a_javascript_error_keeps_its_bug`, `test_a_node_assertion_keeps_its_message`, `test_a_java_exception_keeps_its_message`, `test_an_elixir_custom_exception_keeps_its_message`, `test_an_elixir_custom_exception_keeps_its_bug`, `test_every_inner_error_of_an_aggregate_counts`, `test_a_threads_error_printed_before_the_programs_own_counts`, `test_a_rust_panic_keeps_its_program_place_in_every_form`, `test_valgrinds_error_is_read_under_its_prefix`, `test_deep_recursion_is_one_failure_however_deep_the_stack_was_cut`
another message (any line, past a blank line, not UTF-8, an exit status), innermost function, frame line, failed test or cause | another failure; a weak fallback says what it compared | `test_different_message_is_a_different_failure`, `test_different_innermost_function_is_a_different_failure`, `test_failed_tests_are_part_of_it`, `test_a_chained_exception_names_its_cause`, `test_every_line_of_a_message_counts`, `test_a_message_of_several_lines_keeps_its_reason`, `test_a_python_message_with_a_blank_line_keeps_its_detail`, `test_a_python_message_with_a_blank_line_keeps_its_bug`, `test_a_python_message_runs_on_past_a_blank_line_in_any_wording`, `test_a_message_over_a_blank_line_counts_in_other_languages`, `test_a_message_over_a_blank_line_keeps_its_bug_in_any_wording`, `test_output_that_is_not_utf8_keeps_its_bytes_apart`, `test_a_message_under_a_line_that_ends_in_a_colon_counts`, `test_an_exit_status_in_a_message_is_kept`, `test_an_exit_status_in_a_message_keeps_a_crash_apart`, `test_a_chained_cause_survives_windows_line_ends`, `test_a_shrink_keeps_the_cause_of_a_chained_exception`, `test_check_tells_three_causes_apart`
an answer failing as the target by fingerprint but not by whole error | searched again (see How it works) | `test_an_answer_that_fails_on_another_key_is_searched_again`, `test_an_answer_failing_on_another_key_the_input_names_is_searched_again`, `test_a_diff_answer_failing_on_another_key_of_the_code_is_searched_again`, `test_a_copy_of_the_input_must_be_what_is_left_of_the_targets`, `test_an_answer_whose_whole_error_differs_again_is_not_verified`, `test_strict_keeps_what_the_signature_cuts`, `test_strict_masks_text_copied_from_the_input`, `test_the_check_searches_again_only_when_each_run_differs_in_full_alone`
an answer printing a new line or `file:line`, or not the first error | searched again; still: NOT verified, naming the line | `test_a_new_line_above_the_same_last_line_is_searched_again`, `test_an_answer_that_still_prints_a_new_line_is_not_verified_and_says_which`, `test_a_line_the_original_never_printed_fails_and_a_planted_one_still_does`, `test_a_place_outside_the_input_must_be_one_the_original_named`, `test_an_answer_that_loses_the_first_error_fails`, `test_a_runners_progress_and_closing_brackets_are_left_out_but_not_more`, `test_a_warning_the_answer_gives_is_no_new_line_but_an_error_is`, `test_passing_test_lines_and_tool_lock_chatter_are_no_new_lines`, `test_progress_without_dots_and_node_test_bootstrap_frames_are_no_new_lines`, `test_what_an_assertion_received_is_part_of_the_whole_error`
a shrunk answer whose error says other numbers (`got 0` for `got 1005`) | said with both errors, searched again; still: NOT verified (not in `diff`, where one of two causes may rightly differ) | `test_a_go_panic_with_other_indexes_is_searched_again_keeping_them`, `test_a_sum_that_comes_out_otherwise_is_not_a_bare_verified`, `test_a_unittest_assertion_with_other_numbers_keeps_the_call_that_made_them`, `test_a_number_that_says_where_in_the_input_may_change`, `test_a_number_that_changes_from_run_to_run_may_change`
a whole error that changes between runs; GOOD failing like BAD by fingerprint only | only fingerprints compared (said); GOOD by whole error | `test_a_whole_error_that_changes_between_runs_is_not_compared`, `test_a_whole_error_that_changes_between_runs_still_tells_a_key_apart`, `test_a_whole_error_that_changes_only_after_the_first_runs_is_dropped_too`, `test_good_that_fails_alike_only_by_its_summary_is_told_apart`
BAD without the answer failing another way | says how; prefers an answer whose revert passes (up to `64` changes) | `test_diff_reports_other_revert_failure_and_prefers_clean_revert`
lines replaced by more or fewer lines | similar lines paired, so one changed line is one change (up to `2500` old × new lines) | `test_unequal_diff_replace_hunk_pairs_matching_lines`, `test_diff_reports_other_revert_failure_and_prefers_clean_revert`
`--max-runs` running out in a second search | says what was set aside | `test_second_search_running_out_of_budget_says_what_happened`
C with `{` on its own line; a JSON array of unindented items | the `{` joins the line above; an item ends at its closer | `test_a_brace_on_its_own_line_goes_with_its_header`, `test_an_item_ends_at_its_own_closer`
two changes that fail only together, far apart | both kept | `test_two_coupled_culprits_far_apart`
a renamed file with one bad line; a binary file moved unchanged; a folder whose files all go | that line, not the rename; a rename; the folder goes too | `test_a_line_edit_without_the_rename`, `test_diff_trees_with_a_rename`, `test_a_moved_binary_file_is_a_rename`, `test_a_folder_whose_files_all_go_is_gone_too`
GOOD failing only once the search has begun | refused: flaky, or needs more than GOOD and BAD | `test_good_failing_only_during_the_search_is_called_flaky`, `test_good_failing_mid_search_after_being_cached_is_called_flaky`
**Hostile commands** | |
a command that hangs | the timeout kills its process tree; with no `--timeout`, a line after `10` s says whittle waits | `test_timeout_is_a_failure_and_kills_the_whole_tree`, `test_kill_tree_falls_back_when_tree_kill_fails`, `test_kill_tree_ends_a_tree_without_a_job`, `test_a_run_with_no_timeout_says_it_is_waiting`, `test_short_runs_one_after_another_are_no_hang`, `test_a_run_under_a_timeout_says_nothing`
a machine busy mid-search, no `--timeout` | if the original is now 1.5x slower too, the timeout grows (to 10x at most, said); else a hang costs one timeout | `test_shrink_on_a_slower_machine_finds_the_small_answer`, `test_diff_on_a_slower_machine_finds_the_one_change`, `test_a_candidate_that_hangs_stays_cheap`, `test_a_timeout_given_changes_nothing`, `test_max_runs_counts_the_runs_that_time_the_original`
Ctrl-C, SIGTERM or SIGHUP while a run hangs | stops at once, Windows too: runs killed, folders gone, exit 130 or the signal's code | `test_ctrl_c_is_not_held_up_by_a_run_that_hangs`, `test_ctrl_c_in_the_first_runs_exits_130_and_kills_them`, `test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best`, `test_sigterm_or_sighup_to_whittle_cleans_up_like_ctrl_c`
a child left in the background (`setsid`, `start /b`) | killed after each run (macOS: Limits) | `test_what_a_run_leaves_in_the_background_is_killed`, `test_a_child_that_leaves_its_process_group_is_killed_too`
a run that deletes, rewrites (in the same clock tick too), replaces or adds files | the next run gets GOOD's files; links never followed | `test_a_run_that_changes_its_tree_does_not_leak_into_the_next`, `test_what_a_run_creates_in_its_folder_is_gone_before_the_next`, `test_what_a_run_creates_beside_a_shrink_input_is_gone_before_the_next`, `test_a_rewrite_in_the_same_clock_tick_is_seen_by_its_content`, `test_a_rewrite_out_of_the_latest_tick_is_seen_by_its_size`, `test_a_rewrite_that_keeps_the_old_time_is_seen_by_its_size`, `test_a_same_size_rewrite_that_keeps_the_old_time_is_seen_by_its_change_time`, `test_a_run_that_swaps_a_file_and_a_folder_gets_goods_tree_back`
a run leaving read-only files or folders | writable again for the next run; work folders go | `test_work_folders_go_even_when_a_run_leaves_read_only_files`, `test_a_run_that_makes_a_folder_read_only_gets_goods_tree_back`, `test_folders_a_run_made_read_only_or_unreadable_still_go`, `test_a_run_that_locks_its_own_folder_gets_a_new_one`, `test_a_run_that_makes_a_file_read_only_does_not_stop_the_search`, `test_a_run_that_makes_a_file_read_only_gets_a_writable_copy_back`
a relative script path in a folder diff | a hint: the command runs inside each copy | `test_a_relative_script_in_a_folder_diff_gets_a_hint`
a command with no `{}` | the candidate on stdin; if an empty input fails the same way: stopped, as the program may read the file by its name (`--in-place` writes candidates there) | `test_stdin_is_fed_when_there_is_no_placeholder`, `test_a_command_with_no_braces_that_never_reads_a_candidate_is_said_not_shrunk`, `test_with_in_place_a_command_with_no_braces_shrinks_the_file_it_reads_by_name`
an input needing its neighbours (`conftest.py`), or a command writing into its folder | runs beside the input, or one at a time; in its place only with `--in-place`, else stopped before the search | `test_a_script_importing_a_file_beside_it_keeps_its_failure`, `test_a_test_file_using_a_conftest_fixture_keeps_its_failure`, `test_a_build_into_the_start_folder_runs_one_at_a_time`, `test_without_in_place_whittle_stops_before_writing_in_the_input_s_place`, `test_with_in_place_candidates_go_in_the_input_s_place_and_it_comes_back`, `test_a_hard_kill_leaves_the_original_restorable_and_the_next_start_puts_it_back`, `test_closing_the_console_window_puts_the_original_back`
files the runs make or rewrite; your edit to one | left as the runs left them, and named; your edit kept | `test_a_counter_a_run_leaves_is_seen_by_the_next_so_the_demo_ends_in_more_than_one_way`, `test_a_file_the_runs_rewrote_or_made_is_left_as_they_left_it_and_named`, `test_your_edit_to_a_file_the_runs_rewrote_is_kept`, `test_another_whittles_candidates_are_never_written_back`
a command that deletes or rewrites its own input (a formatter) | the bug found; the input back byte for byte, or, if it may hold your edit, left with the original beside it | `test_a_command_that_deletes_its_input_finds_the_bug_and_the_input_comes_back`, `test_a_formatter_finds_its_bug_and_the_input_comes_back_unformatted`, `test_a_diff_whose_command_deletes_what_it_reads_leaves_good_and_bad_as_they_were`, `test_your_edit_during_the_first_run_of_a_command_that_leaves_its_input_is_kept`, `test_a_hard_kill_while_the_command_rewrites_its_input_leaves_it_to_the_next_start`
a tool's own cache (`__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`) | runs stay side by side; pytest's counts when the command reads it (`--lf`, `--ff`, `--nf`, `--sw`) | `test_a_tools_own_cache_folders_leave_the_runs_side_by_side`, `test_pytests_cache_still_counts_when_the_command_reads_it`
a test file its runner finds by name (`calc.test.js`) | the answer keeps the ending (`calc_whittled.test.js`) | `test_a_jest_test_files_answer_keeps_the_ending_jest_looks_for`, `test_a_test_file_s_answer_gets_a_name_its_tool_runs`, `test_an_answer_name_that_cuts_the_summary_elsewhere_gets_one_as_long_as_the_input`
**The search itself** (generated cases) | |
any failure on up to 10 units; a token that can go only once a long word shrinks | no one unit can go, as brute force finds; in `shrink`, no one token, and no one byte of a long run | `test_answer_is_one_minimal_by_brute_force`, `test_a_token_that_only_becomes_removable_after_the_long_word_shrinks_goes_too`
one run at a time | before the pair step, exactly the runs of textbook ddmin | `test_runs_exactly_what_a_sequential_ddmin_runs`
the whole search, up to 12 units | no unit, and at 10 or fewer no pair, can go: brute force agrees | `test_whole_search_ends_where_no_unit_or_pair_can_go`
`-j 1` and `-j 8` | the same answer, unless runs write subfolders | `test_parallel_runs_never_change_the_answer`, `test_same_answer_with_one_or_four_jobs`
any subset of a diff's changes; blocks at every indentation level | the files a reference patcher builds; no byte lost | `test_any_subset_of_edits_matches_a_reference_patch`, `test_blocks_lose_no_byte_at_any_level`
`--max-runs`, or Ctrl-C mid-round | the best so far (Ctrl-C: exit 130, unchecked; after a minute a line says Ctrl-C keeps it); never past `--max-runs`, checks included, at any `-j` | `test_max_runs_writes_the_best_so_far`, `test_an_interrupt_keeps_the_best_answer_so_far`, `test_max_runs_is_never_passed_with_parallel_jobs`, `test_max_runs_in_diff_stops_after_trust_runs_and_skips_second_search`, `test_max_runs_counts_every_run_the_check_too`, `test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best`, `test_a_long_search_says_once_that_ctrl_c_keeps_the_smallest_case`

Each bad input below ends in one sentence, no traceback:

<!-- run bad -->
```
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 -c pass
whittle: tests/fixtures/prices.json passes in all 3 runs, so there is nothing to find
[0.5 s, exit 1]
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/flaky.py counter.txt
the command writes into the folder it runs in (counter.txt), so whittle runs it one at a time; each run sees what the runs before it left, as yours do
whittle: tests/fixtures/prices.json ends in more than one way: exit 1: KeyError: 'session' in <module> (flaky.py:10) | exit 1: TimeoutError: upstream slow in <module> (flaky.py:12) | pass
see `whittle check` for how often each happens, or use --match or --any-failure
whittle: your command made: counter.txt; left as its runs left them
[0.8 s, exit 1]
$ python3 whittle.py diff v0.1 v0.2 -- python3 tests/fixtures/price.py {}
whittle: v0.1 is not a file, a directory or a git revision of the repository here
git says: fatal: Not a valid object name v0.1
[0.6 s, exit 1]
```
<!-- end bad -->

A bug in whittle itself also ends in one sentence, exit `70`, its traceback saved in a `whittle-error-*.txt`
file in the temp folder.

**Break it yourself.** `python3 tests/real/hostile_survey.py` runs a catalog of hostile inputs ([full run](docs/runs/survey.txt)):

<!-- run survey -->
```
$ python3 tests/real/hostile_survey.py
...
[219.1 s, exit 0]
```
<!-- end survey -->

## Limits

- A rare flake can pass all the first runs; raise `--runs` to catch it.
- Errors differing only in masked text (paths, numbers, ids, long quoted values) or copied input read as one failure; `--match` can pin one.
- Quoted keys count up to `40` characters (missing keys: any length); a key that changes every run looks flaky.
- Text with two slashes or a file ending (`a/b/c`, `x/y.z`) is masked as a path, even in prose; one slash between words (`int/float`) is not.
- Input that an error message repeats without quotes cannot shrink where the repeat falls in the message's first `120` characters.
- No one token (or byte of a long run) can go from a `shrink` answer, nor at `10` units or fewer a pair; a line or
  block kept by an earlier round is not tried whole again, so an answer is not always the smallest.
- Bytes are tried one by one only inside runs of more than `16` letters, digits or blanks.
- Brackets and comma items get rounds for the `12` shallowest nesting depths only.
- `diff` never splits a binary file.
- The same whole error is not always the same cause: a Jest test cut from `"2h30m"` to `"2h"` fails with the same values because its expectation is now wrong. Read the answer before fixing from it.
- Past `128` KB, an output stream is read as its first and last `64` KB plus at most `100` error-looking lines from the next `16` MB; `--match` sees only that.
- Copies for `diff` skip folder links, junctions, submodules and empty folders, and lose file permissions: run scripts as `sh run.sh`.
- On Windows, a rewrite that keeps a file's size and modification time goes unnoticed.
- Only the top level of the start and input folders is watched for files runs leave or rewrite.
- A command that changes its own input runs one at a time.
- Where nothing can go, a search costs about four runs per token, and the pair step up to `45` more; `--max-runs`
  caps it.
- Where `--max-runs` stops depends on `-j`; a second search can double the runs.
- On macOS, a daemon a run starts can outlive it.
- An environment dump of `KEY=VALUE` lines cannot hold a value over several lines; use `env -0`.
- `{}` is replaced inside words too, so a command cannot receive a literal `{}`.
- An answer may print fewer lines than the original, if it keeps the first error.
- Held-out tries still end wrong but called verified in these cases: {{HELDOUT-LIMITS}}.

## How we know the tests catch bugs

`python3 tests/real/mutate.py` plants known bugs in a copy of the code, one at a time; the tests must catch
each:

<!-- run mutate -->
<!-- end mutate -->

`python3 tests/real/ablation.py` undoes one design decision at a time, to show what each buys:

<!-- run ablation -->
<!-- end ablation -->

## How AI tools were used

TODO before submission: written by the team at the code walk-through (rule R7).

## Tests

`tests/real/` needs git and network; `tests/fixtures/` holds the broken programs.
`python3 tests/real/readme_runs.py` regenerates every output here; it fails if a number in
the text was printed by no run, or a run broke.

<!-- run tests -->
```
$ python3 -m unittest discover -s tests
...

OK (skipped=2)
[265.3 s, exit 0]
```
<!-- end tests -->
