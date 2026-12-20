# whittle

**Find the smallest thing that still breaks it.** Give whittle something that fails, plus the command that shows
the failure. It hands back the smallest piece that still fails *the same way*, and checks the answer before it says
so.

**Discipline: Precision.** One command runs the tests: `python3 -m unittest discover -s tests` (a few minutes;
Python 3.9+, standard library only, nothing to install). Every edge case whittle claims to handle names the test that proves it
([Edge cases](#edge-cases-and-the-test-behind-each)); the ones it does not handle are under [Limits](#limits).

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

| You have | whittle tells you |
|---|---|
| a big input that crashes a program | the few bytes that still crash it the same way (`shrink`) |
| a good and a bad config, or environment | which change breaks it (`diff`, `diff --env`) |
| a good and a bad version of the code | which changed lines break the tests (`diff` on folders or git revisions) |
| a failure you don't trust | whether it is stable, and every way it ends (`check`) |

## Try it in five minutes

```
git clone https://github.com/LippInc/whittle && cd whittle
python3 -m unittest discover -s tests                            # the test suite
```

A price list with one bad price (`"1,50"`) crashes a script that totals it; whittle shrinks it to the smallest list
crashing it the same way:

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

**A regression in pytest** (above): the pull request, the commit, and `--match` in [docs/runs/pytest.txt](docs/runs/pytest.txt).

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

whittle is delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing Input", 2002), with a
thin layer per mode (`shrink.py`, `diff.py`, `check.py`). `whittle.py` runs the package `whittlelib/`:

1. **Trust the failure first** (`checking.py`). The failing case runs `--runs` times (default 3); passing or flaky cases stop here.
   Later runs time out at three times the slowest, plus a second.
2. **Name the failure** (`output.py`, `suites.py`, `masking.py`, `fingerprint.py`). A fingerprint is how the run ended (exit code, signal or timeout) plus what survives input
   changes: for test runners, every failing test and its failure; else the exception (any name; the languages in the table below), its message
   (all lines, 120 characters), cause and innermost frame (program lines kept; input lines masked); else a compiler's
   first error (coded or plain `error:`) and notes. Paths, numbers (not exit statuses), ids, quoted values (not keys,
   short names or missing keys of any length), addresses and times are masked. Weak fallbacks (exit code, summary or
   last line only) say so on `target:` and `verified:`.
3. **Search** (`search.py`, `rounds.py`; runs: `runner.py`, `workspace.py`, `processes.py`). Units (blocks, lines,
   tokens, changes, variables) split into chunks; chunks and complements are tried; a matching candidate becomes
   the new set, else chunks halve to single units (1-minimal).
4. **Check, strictly** (`checking.py`). `verified`: every check run failed as the target, by fingerprint and *whole* error (2,000 characters; paths, ids, numbers masked, input copies matching the original's); and every printed line is one the original printed (source copies, warnings, passing tests, progress, explain footers, bracket layout aside), with no new `file:line` outside the input and the first error kept. Else whittle shows it and searches again; if `--max-runs` expires there, it explains what was set aside instead of returning the input as verified. Still different or flaky: NOT verified, exit 1. If BAD minus a diff's answer fails another way, whittle prints how and prefers a clean revert.
5. **Where it runs** (`places.py`). The original and the saved answer run where they are, from the start folder;
   candidates run as copies, else beside the original (`app.py` -> `aw1.py`). Only with `--in-place` do they run in
   its place (the original kept as `FILE.whittle-backup`, put back at the end, on Ctrl-C, SIGHUP or a closed console
   window, else at the next start); without it whittle stops there, exit 2, your file untouched. A command with no
   `{}` gets each candidate on standard input: if an empty input fails the same way, the program may read FILE by its
   name, so whittle stops (exit 1) and says to put `{}` in, or to use `--in-place`, which then writes each candidate
   at FILE from the start.
   The answer is `FILE.whittled.EXT`, or `STEM_whittled.EXT` beside the original when a tool cannot import the first
   or runs only `*_test.EXT` files (`go test`); if no name it can take runs, whittle says so instead of "flaky". An
   empty answer that fails only beside what earlier runs left in the folder (a build's `out/`) is NOT verified.
   Nothing is reset between runs: each sees what earlier runs left, as yours do. whittle removes only its own files
   (candidates, backup, its candidates' bytecode) and writes back only the input it replaced; any other file that
   changed while it ran, by the runs, by you or by another program, is left as it is and named in one line. If the
   input itself changes while candidates run in its place, whittle stops and leaves it, the original in the backup.

| Mode | Units, coarse to fine | A candidate is |
|---|---|---|
| `shrink FILE` | indentation blocks, lines, brackets, comma items, clauses, tokens, bytes of long words | the file with units removed |
| `diff GOOD BAD` (files, folders, git revisions) | files, hunks, indentation blocks, lines | GOOD plus some changes |
| `diff --env` | variables | GOOD's environment plus some BAD values |
| `check` | none | the same command, `--runs` times |

## Decisions

- **Same failure, not same words.** Grep drifts on pytest, any non-zero exit to the easiest bug (mailbox): whittle compares fingerprints.
- **Blocks before lines.** A block is a line, deeper lines under it, and its closer (a lone `{` too): functions and JSON objects go in one step; single-line inputs group brackets and comma items.
- **No shell.** Words after `--` run as given; `{}` becomes the candidate's path, even inside a word.

## Edge cases, and the test behind each

`tests/test_readme.py` fails if a named test is missing.

| Input | What whittle does | Test |
|---|---|---|
| **Empty** | | |
| an empty file | passes: nothing to find | `test_empty_input` |
| a failure needing none of the input | the empty input, said | `test_empty_set_is_interesting`, `test_a_failure_that_needs_no_input_says_so` |
| an input or program that does not exist | one sentence, exit 1 | `test_missing_input`, `test_command_not_found` |
| a device (`CON`, `/dev/null`) or empty name as input | one sentence (a device would be read forever) | `test_a_device_or_an_empty_name_is_one_sentence` |
| a folder for `shrink` or `diff --env` | one sentence | `test_shrinking_a_folder_says_to_use_diff`, `test_an_env_dump_that_is_a_folder_is_one_sentence` |
| a git revision with no files (empty first commit) | an empty tree | `test_an_empty_revision_is_an_empty_tree` |
| an input that does not fail | refused: nothing to find | `test_input_that_does_not_fail` |
| **Malformed** | | |
| raw bytes, invalid UTF-8 | kept byte-exact in the answer | `test_raw_bytes_survive_byte_exact` |
| CRLF line endings, no final newline | kept byte-exact, on screen too; a diff changing only those quotes the lines | `test_crlf_and_no_final_newline_are_kept_byte_exact`, `test_the_answer_on_screen_keeps_its_line_ends`, `test_a_change_in_line_ends_only_is_shown_quoted` |
| JSON that a removal leaves with a dangling comma | comma-aware item groups and tidy drop it (strings kept intact); bare removal tried too | `test_shrink_keeps_the_real_bug`, `test_commas_the_file_has_itself_are_kept`, `test_a_removal_that_fails_only_with_its_comma`, `test_json_trailing_commas_shrink_even_when_strings_hold_commas`, `test_item_rounds_split_comma_items_and_empty_brackets` |
| an environment dump with a NUL byte in a value | one sentence: no variable can hold one | `test_a_nul_byte_in_an_env_dump_is_one_sentence` |
| an environment dump in UTF-16 (PowerShell's `set`), with a BOM, or empty | read; empty refused | `test_env_dumps_in_utf16_or_with_a_bom`, `test_an_env_dump_with_no_variables_is_one_sentence` |
| values that span lines (an `env -0` dump, CR LF too) | one variable per NUL, as is; the answer quotes them | `test_diff_environments_read_from_env_0`, `test_a_value_of_an_env_0_dump_keeps_its_cr_lf` |
| a file against a folder or revision, or a name that is a file or folder here and a revision (`main`) | refused | `test_a_file_against_a_tree_is_refused` |
| a file in GOOD that is a folder in BAD, or the reverse | both changes named; a tree needing both never runs | `test_a_file_that_becomes_a_folder_and_back` |
| names that differ only in case (`notes.txt`, `NOTES.txt`) | where names ignore case (Windows, macOS): never both in one run; a revision holding both refused | `test_names_that_differ_only_in_case`, `test_a_revision_holding_two_names_that_differ_only_in_case` |
| a git revision with paths holding `..`, `/`, `\`, a drive, or a name git refuses on Windows (`a:b`, `CON`, `x.`, `.GIT`, `GIT~1`) | refused before any write | `test_revision_with_paths_outside_its_tree_is_refused`, `test_a_name_with_a_backslash_is_refused_on_windows`, `test_names_windows_cannot_write_are_refused`, `test_git_dir_names_are_refused_on_windows`, `test_a_revision_holding_dot_git_or_short_name_is_refused_on_windows` |
| a git revision holding a file named `NUL`, on Windows | refused: Windows resolves it outside | `test_a_device_path_on_another_drive_is_refused_on_windows` |
| a git revision starting with `-` | refused, never passed to git | `test_revision_starting_with_a_dash_is_refused` |
| a git revision without git installed, or that git cannot read | one sentence, with git's reason | `test_a_revision_with_no_git_installed_is_one_sentence`, `test_a_revision_git_cannot_read_says_why` |
| a git revision with export-ignore or export-subst files | read byte for byte | `test_a_revision_is_read_as_committed` |
| a git revision with a symlink or submodule | skipped, never written | `test_a_revision_skips_links_and_submodules` |
| a folder holding a link back to itself (symlink, or Windows junction), a link to nowhere, a pipe | not entered or copied; said | `test_a_link_to_a_folder_is_not_entered`, `test_links_and_pipes_a_tree_holds_are_said_to_be_skipped` |
| a folder with an unreadable subfolder | one sentence, exit 1 | `test_an_unreadable_subfolder_is_one_sentence` |
| a bad, empty or too big `--match` pattern (`a{5000000000}`) | one sentence, no run | `test_bad_match_patterns_are_one_sentence` |
| a `--match` pattern that backtracks without end (`(a+)+b`) | one sentence after 10 s; Ctrl-C works; a killed whittle leaves no search | `test_a_runaway_match_pattern_is_one_sentence`, `test_ctrl_c_stops_a_runaway_match_pattern`, `test_a_killed_whittle_leaves_no_search_behind` |
| `--match` with `^`/`$` on CRLF output, or a pattern that misses | `^`/`$` match per line; a miss is said | `test_match_handles_crlf_and_multiline_anchors`, `test_match_anchors_work_with_crlf_and_no_match_says_so` |
| a folder, read-only file or pipe where the answer goes | one sentence before the search | `test_an_answer_path_in_the_way_stops_before_the_search`, `test_an_answer_path_that_is_a_pipe_stops_before_the_search` |
| a Hidden, System, unwritable or name-sensitive answer (`javac`, `rustc`) | Hidden/System overwritten; name-sensitive saved to `STEM.whittled/FILE`; unsaved: answer and reason printed, exit 1 | `test_a_hidden_or_system_answer_file_is_overwritten_on_windows`, `test_an_unwritable_answer_file_still_prints_the_answer`, `test_write_file_overwrites_hidden_and_truncates`, `test_shrink_prints_answer_when_saving_fails`, `test_saved_answer_is_verified_and_keeps_original_name_when_tool_needs_it` |
| a `--timeout` too short for the program to start | `shrink`'s empty answer or `diff`'s refusal says to raise it | `test_a_failure_that_needs_no_input_says_so`, `test_a_timeout_too_short_for_a_diff_says_to_raise_it` |
| wrong inputs, no `--`, an option set to 0, a negative, `nan`, `inf`, a `--timeout` past 11 days, `--runs` past 100,000, `-j` past 256, an option the mode does not use | the usage and the option's name, exit 2 | `test_usage_errors`, `test_a_bad_number_names_its_option` |
| stdout closed at start (`>&-`) | runs; no traceback | `test_a_closed_stdout_is_no_traceback` |
| **Huge** | | |
| a 20 MB file, the culprit inside one long word (of letters only too: 1 MB) or 100 KB of blanks | shrinks to the culprit; a long message costs no time | `test_a_20_mb_file_shrinks_to_its_one_bad_token`, `test_a_big_input_and_a_long_message_stay_quick`, `test_a_culprit_inside_a_long_word_shrinks_to_itself`, `test_a_culprit_inside_one_long_word_of_letters`, `test_a_culprit_inside_a_long_run_of_blanks`, `test_a_word_of_a_megabyte_is_cut_into_pieces_first`, `test_the_cache_of_searched_pieces_stays_bounded_and_right` |
| a command printing megabytes (cut inside a UTF-8 character too), or long runs of blanks | reads each stream's first and last 64 KB (see Limits), in linear time | `test_a_utf8_output_cut_inside_a_character_is_still_utf8`, `test_a_long_run_of_blanks_takes_no_time`, `test_an_error_after_a_flood_is_seen_in_bounded_time`, `test_an_error_on_stderr_survives_a_flood_on_stdout`, `test_an_error_before_a_long_dump_on_the_same_stream_is_seen`, `test_match_sees_a_needle_before_a_long_log` |
| a message quoting a long input (`'`, escaped `\'`, JSON's `\"`, `‘’`, backticks; Windows' code page) | shrinks to culprit (unquoted: see Limits) | `test_an_exception_that_echoes_a_long_input_still_shrinks`, `test_a_quoted_input_shrinks_to_its_culprit`, `test_same_lets_a_long_quoted_value_shrink`, `test_curly_quotes_and_backticks_are_quoted_values`, `test_output_in_the_windows_code_page_is_read`, `test_an_unquoted_echo_of_the_input_is_not_searched_again`, `test_mask_handles_escaped_quotes_in_quoted_values`, `test_an_escaped_quote_inside_a_quoted_input_still_shrinks`, `test_an_input_quoted_through_json_escapes_is_one_quoted_value` |
| an input nothing can be removed from | kept whole (100 %); flat memory | `test_nothing_to_remove_reads_100_percent`, `test_search_stays_small_when_nothing_can_go` |
| a tree of many files (in GOOD or BAD) | fewer runs at a time: each needs its own copy | `test_a_large_tree_gets_fewer_parallel_runs`, `test_a_small_good_against_a_large_bad_gets_fewer_parallel_runs` |
| a folder of hundreds of files moved (`src/` to `lib/`) | paired in seconds, by bytes or shared lines (git's 50 % rule) | `test_a_folder_rename_pairs_quickly` |
| two long files, few changes (tens of thousands of JSON lines) | diffed in a moment | `test_a_long_file_diffs_quickly` |
| a long search | a progress line on a terminal; none in a log or pipe | `test_a_terminal_gets_one_line_that_is_cleared_at_the_end`, `test_a_log_or_a_pipe_gets_nothing` |
| **Ambiguous** | | |
| a flaky failure | refuses; `check` lists every outcome; an answer not failing again is NOT verified (exit 1) | `test_flaky_input_is_refused`, `test_check_lists_every_outcome`, `test_an_answer_that_does_not_fail_again_is_not_verified` |
| GOOD equal to BAD, or failing the same way | refuses: the difference is not the cause | `test_good_equal_to_bad`, `test_good_fails_too` |
| two bugs in one input | keeps the one given (`--any-failure` drifts to the easier) | `test_mailbox_keeps_the_stdlib_bug_and_any_failure_drifts`, `test_any_failure_drifts_to_an_easier_bug` |
| one exception for two keys (`KeyError: 'name'`, `'col1'`, `'first name'`, `'item 1'`, `'žanr'`; missing keys of any length) | two failures: the quoted key stays (digits, spaces too; a missing key at any length) | `test_a_different_key_is_a_different_failure`, `test_a_key_with_a_dash_a_dot_or_a_digit_is_a_different_failure_too`, `test_keys_differing_only_in_digits_are_different_failures`, `test_keys_with_spaces_are_different_failures`, `test_keys_with_spaces_and_digits_are_different_failures`, `test_mask_keeps_spaced_keys_with_digits`, `test_brackets_split_single_line_groups`, `test_mask_keeps_keys_in_any_script`, `test_missing_keys_keep_their_full_key_in_every_language`, `test_missing_key_of_any_length_stays_intact_when_shrinking` |
| paths (relative too, or holding UUID/temp ids), numbers, ids (with or without `0x`), times changing between runs; colour codes | same failure | `test_same_failure_with_different_paths_numbers_and_times`, `test_paths_numbers_addresses_and_ids_do_not_split_a_failure`, `test_colour_codes_are_not_part_of_it`, `test_ids_without_0x_do_not_split_a_failure`, `test_an_id_in_a_message_does_not_stall_a_shrink`, `test_relative_paths_that_change_first_folder_stay_one_failure`, `test_relative_paths_that_change_between_runs_still_shrink`, `test_paths_holding_volatile_ids_collapse_to_one_path` |
| output holding mask's `<\x00>` or `<\x01>` tag and quotes | tag intact, nothing doubled | `test_mask_keeps_stray_nul_tags_in_the_input`, `test_mask_keeps_a_stray_slot_tag_in_the_input` |
| backslash escapes (`\z`, `\777`, `\x81\x82`, `\u00e9clair`, `\\`, `\*`, `\N{...}`) | kept intact, not masked as paths | `test_mask_keeps_backslash_escapes_and_masks_real_paths`, `test_backslash_escapes_are_not_masked_as_paths`, `test_mask_keeps_octal_consecutive_and_punctuation_escapes`, `test_octal_and_consecutive_escapes_keep_their_bug`, `test_an_escape_before_a_path_keeps_two_failures_apart` |
| compiler/linter output (clang, gcc, mypy, rustc/cargo, javac, tsc, csc, MSBuild, ESLint, ghc, Elm banners, webpack, esbuild, bun, jq, flake8, pylint); linker errors (GNU ld `undefined reference to`, Apple ld, MSVC `LNK2019`); driver line (`make: ***`, `collect2: ... ld returned 1`) | first error with detail lines (`symbol:`/`location:`, `note:`), missing symbol kept; never a count or driver line (a driver line alone: a weak target, said so) | `test_compiler_diagnostic_takes_the_first_error_without_location`, `test_compiler_output_keeps_the_real_error_instead_of_the_summary`, `test_what_a_compiler_prints_under_its_error_counts`, `test_a_rustc_error_keeps_what_it_prints_under_it`, `test_a_count_of_errors_is_not_the_error`, `test_a_linter_keeps_its_error_not_its_count`, `test_a_linter_takes_the_first_error_without_its_place`, `test_a_linter_with_two_errors_keeps_the_first`, `test_compiler_first_error_counts_without_a_code`, `test_compiler_shrink_rejects_a_new_plain_error_before_the_target`, `test_a_compiler_error_with_its_message_under_its_header_is_the_first`, `test_a_drivers_line_over_the_error_is_not_the_error`, `test_first_error_holds_for_every_error_report_shape`, `test_bun_build_first_error_bun_test_no_echoed_source_and_jq_line_number`, `test_compiler_detail_lines_and_missing_symbol_decide`, `test_a_linkers_first_error_is_the_target_not_the_drivers_last_line`, `test_a_drivers_line_alone_is_a_weak_target` |
| saved answer name in other spellings (module stem, dotted, class stem, lower-case) or whittle's run folder in paths/test ids | mapped to the input's place; real names stay distinct; failure naming a whittle work folder refused | `test_the_inputs_saved_name_in_any_spelling_is_no_new_line_and_a_new_one_still_is`, `test_saved_module_stem_verifies_and_new_module_fails`, `test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart`, `test_test_file_with_run_folder_in_nodeids_shrinks_and_verifies`, `test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched`, `test_work_folder_failure_is_refused_before_searching` |
| interleaved non-error logs (`INFO`/`DEBUG`/`WARN`, JUL, Go, Rust, JSON); random token with input echo, reordered set, asyncio `Task-N` | non-error logs dropped (`ERROR`/`FATAL`/`SEVERE` kept); fixed-frame random tokens, reordered sets and `Task-N` match | `test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay`, `test_interleaved_info_logs_shrink_deterministically`, `test_random_token_with_echo_and_reordered_set_both_shrink_and_verify`, `test_asyncio_task_number_and_reordered_set_match_in_lines_and_mask`, `test_asyncio_task_shrinks_and_single_line_json_drops_unused_fields` |
| diff revert failing another way, or unequal replace hunk; `--max-runs` expiring in a second search | pairs similar lines, reports the revert failure, prefers a clean revert; explains budget exhaustion (never returns input as verified) | `test_unequal_diff_replace_hunk_pairs_matching_lines`, `test_diff_reports_other_revert_failure_and_prefers_clean_revert`, `test_second_search_running_out_of_budget_says_what_happened`, `test_passing_test_lines_and_tool_lock_chatter_are_no_new_lines`, `test_progress_without_dots_and_node_test_bootstrap_frames_are_no_new_lines`, `test_letters_only_splits_long_runs_without_retrying_every_token` |
| test runners (unittest, pytest, node, cargo, jest, vitest, mocha, go, rspec, dotnet, JUnit/Maven/Gradle, PHPUnit) | every failing test and its failure (answers need only the first); summary, noise ignored | `test_test_runners_name_every_failing_test_and_its_failure`, `test_test_runner_shrink_keeps_the_first_failing_test_and_its_error`, `test_one_failing_test_is_the_target_and_the_others_may_go` |
| an exception of any name in Python, JavaScript, Java, Node, C#, PHP, Elixir (`NegativeBalance`); aggregates (`ExceptionGroup`, `AggregateError`); a thread's error first; Rust panics; valgrind; deep recursion | named with its message; never an indented log line (`--- x ---`) or later output; each inner error (one lost or gained differs); the thread's error too; a panic's place; memcheck's error; the recursing frame | `test_an_exception_of_any_name_keeps_its_message`, `test_an_indented_log_line_is_not_a_stack_frame`, `test_what_python_prints_after_its_message_is_not_part_of_it`, `test_java_and_node_exceptions_keep_their_messages`, `test_other_languages_and_tools_keep_their_message`, `test_a_custom_exception_keeps_its_bug`, `test_a_javascript_error_keeps_its_bug`, `test_a_node_assertion_keeps_its_message`, `test_a_java_exception_keeps_its_message`, `test_an_elixir_custom_exception_keeps_its_message`, `test_an_elixir_custom_exception_keeps_its_bug`, `test_every_inner_error_of_an_aggregate_counts`, `test_a_threads_error_printed_before_the_programs_own_counts`, `test_a_rust_panic_keeps_its_program_place_in_every_form`, `test_valgrinds_error_is_read_under_its_prefix`, `test_deep_recursion_is_one_failure_however_deep_the_stack_was_cut` |
| another message (any line, past a blank line too, not UTF-8, or exit status), innermost function, program frame line, failed test or cause (CRLF too); weak fallback | another failure; the weak fallback says what was compared | `test_different_message_is_a_different_failure`, `test_different_innermost_function_is_a_different_failure`, `test_failed_tests_are_part_of_it`, `test_a_chained_exception_names_its_cause`, `test_every_line_of_a_message_counts`, `test_a_message_of_several_lines_keeps_its_reason`, `test_a_python_message_with_a_blank_line_keeps_its_detail`, `test_a_python_message_with_a_blank_line_keeps_its_bug`, `test_a_python_message_runs_on_past_a_blank_line_in_any_wording`, `test_a_message_over_a_blank_line_counts_in_other_languages`, `test_a_message_over_a_blank_line_keeps_its_bug_in_any_wording`, `test_output_that_is_not_utf8_keeps_its_bytes_apart`, `test_a_message_under_a_line_that_ends_in_a_colon_counts`, `test_an_exit_status_in_a_message_is_kept`, `test_an_exit_status_in_a_message_keeps_a_crash_apart`, `test_a_chained_cause_survives_windows_line_ends`, `test_a_shrink_keeps_the_cause_of_a_chained_exception`, `test_check_tells_three_causes_apart` |
| an answer failing as the target by fingerprint, not by whole error (0 bytes failing on another long key, even one the input names) | says so, shows both, searches again; still different: NOT verified | `test_an_answer_that_fails_on_another_key_is_searched_again`, `test_an_answer_failing_on_another_key_the_input_names_is_searched_again`, `test_a_diff_answer_failing_on_another_key_of_the_code_is_searched_again`, `test_a_copy_of_the_input_must_be_what_is_left_of_the_targets`, `test_an_answer_whose_whole_error_differs_again_is_not_verified`, `test_strict_keeps_what_the_signature_cuts`, `test_strict_masks_text_copied_from_the_input`, `test_the_check_searches_again_only_when_each_run_differs_in_full_alone` |
| an answer printing a line the original never did, a new `file:line` outside the input, or not its first error | searches again; still: NOT verified, with that line | `test_a_new_line_above_the_same_last_line_is_searched_again`, `test_an_answer_that_still_prints_a_new_line_is_not_verified_and_says_which`, `test_a_line_the_original_never_printed_fails_and_a_planted_one_still_does`, `test_a_place_outside_the_input_must_be_one_the_original_named`, `test_an_answer_that_loses_the_first_error_fails`, `test_a_runners_progress_and_closing_brackets_are_left_out_but_not_more`, `test_a_warning_the_answer_gives_is_no_new_line_but_an_error_is`, `test_what_an_assertion_received_is_part_of_the_whole_error` |
| a whole error changing between runs (or only later); GOOD failing like BAD by fingerprint only | not compared (said): fingerprints must match; GOOD compared by whole error | `test_a_whole_error_that_changes_between_runs_is_not_compared`, `test_a_whole_error_that_changes_between_runs_still_tells_a_key_apart`, `test_a_whole_error_that_changes_only_after_the_first_runs_is_dropped_too`, `test_good_that_fails_alike_only_by_its_summary_is_told_apart` |
| C with `{` on its own line; a JSON array of unindented items | the `{` joins the line above; an item ends at its own closer | `test_a_brace_on_its_own_line_goes_with_its_header`, `test_an_item_ends_at_its_own_closer` |
| two changes failing only together, far apart | both kept | `test_two_coupled_culprits_far_apart` |
| a renamed file with one bad line | that line, not the rename | `test_a_line_edit_without_the_rename`, `test_diff_trees_with_a_rename` |
| a binary file moved unchanged | a rename, as in git | `test_a_moved_binary_file_is_a_rename` |
| GOOD failing only once the search has begun | refuses: flaky, or depends on more than GOOD and BAD | `test_good_failing_only_during_the_search_is_called_flaky`, `test_good_failing_mid_search_after_being_cached_is_called_flaky` |
| a folder whose files all go | the folder goes too, as in git | `test_a_folder_whose_files_all_go_is_gone_too` |
| **Hostile commands** | | |
| a command that hangs | timeout ends it and its process tree | `test_timeout_is_a_failure_and_kills_the_whole_tree`, `test_kill_tree_falls_back_when_tree_kill_fails`, `test_kill_tree_ends_a_tree_without_a_job` |
| a command that hangs, no `--timeout` | after 10 s, one line: whittle waits; `--timeout` helps | `test_a_run_with_no_timeout_says_it_is_waiting`, `test_short_runs_one_after_another_are_no_hang`, `test_a_run_under_a_timeout_says_nothing` |
| Ctrl-C (or SIGTERM, SIGHUP) while a run hangs (before or during search) | stops at once, Windows too: exit 130 (signal: its own code), runs killed, folders gone; mid-search keeps the best so far, unchecked | `test_ctrl_c_is_not_held_up_by_a_run_that_hangs`, `test_ctrl_c_in_the_first_runs_exits_130_and_kills_them`, `test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best`, `test_sigterm_or_sighup_to_whittle_cleans_up_like_ctrl_c` |
| a child left in background (`setsid`, daemon, `start /b`) | killed after each run (macOS: see Limits) | `test_what_a_run_leaves_in_the_background_is_killed`, `test_a_child_that_leaves_its_process_group_is_killed_too` |
| a run that deletes, rewrites (even within a clock tick), replaces (by folder or link) or adds files | next run gets GOOD's files alone; links never followed | `test_a_run_that_changes_its_tree_does_not_leak_into_the_next`, `test_what_a_run_creates_in_its_folder_is_gone_before_the_next`, `test_what_a_run_creates_beside_a_shrink_input_is_gone_before_the_next`, `test_a_rewrite_in_the_same_clock_tick_is_seen_by_its_content`, `test_a_rewrite_out_of_the_latest_tick_is_seen_by_its_size`, `test_a_rewrite_that_keeps_the_old_time_is_seen_by_its_size`, `test_a_same_size_rewrite_that_keeps_the_old_time_is_seen_by_its_change_time`, `test_a_run_that_swaps_a_file_and_a_folder_gets_goods_tree_back` |
| a run leaving read-only files (git repo), or making GOOD's files or folders read-only | next run gets writable files; work folders go | `test_work_folders_go_even_when_a_run_leaves_read_only_files`, `test_a_run_that_makes_a_folder_read_only_gets_goods_tree_back`, `test_folders_a_run_made_read_only_or_unreadable_still_go`, `test_a_run_that_locks_its_own_folder_gets_a_new_one`, `test_a_run_that_makes_a_file_read_only_does_not_stop_the_search`, `test_a_run_that_makes_a_file_read_only_gets_a_writable_copy_back` |
| a script named relative to start folder, in a folder diff | hint: command runs inside each copy | `test_a_relative_script_in_a_folder_diff_gets_a_hint` |
| a command with no `{}` | candidate on stdin | `test_stdin_is_fed_when_there_is_no_placeholder` |
| an input needing neighbours (import, `conftest.py`) or a command writing its folder | run beside it (in its place only with `--in-place`); what changed is seen by the next run, named, never removed or written back; an edit to the input stops it | `test_a_script_importing_a_file_beside_it_keeps_its_failure`, `test_a_test_file_using_a_conftest_fixture_keeps_its_failure`, `test_a_build_into_the_start_folder_runs_one_at_a_time`, `test_a_hard_kill_leaves_the_original_restorable_and_the_next_start_puts_it_back`, `test_a_counter_a_run_leaves_is_seen_by_the_next_so_the_demo_ends_in_more_than_one_way`, `test_your_edit_saved_while_the_first_run_goes_is_kept`, `test_another_whittles_candidates_are_never_written_back`, `test_your_edit_to_the_input_while_candidates_run_in_its_place_is_kept`, `test_closing_the_console_window_puts_the_original_back` |
| an input that runs as itself only in its own place, or a command with no `{}` that reads it by name | stops (exit 2 / exit 1) unless `--in-place`; with it, candidates go in its place and it comes back | `test_without_in_place_whittle_stops_before_writing_in_the_input_s_place`, `test_with_in_place_candidates_go_in_the_input_s_place_and_it_comes_back`, `test_a_command_with_no_braces_that_never_reads_a_candidate_is_said_not_shrunk`, `test_with_in_place_a_command_with_no_braces_shrinks_the_file_it_reads_by_name`, `test_a_command_with_braces_whose_empty_input_fails_the_same_way_is_told_so` |
| an empty answer failing only beside a build's leftovers; a test file's answer its tool never runs (`go test`) | NOT verified, names the leftovers; saved as `STEM_whittled_test.EXT`, else says the name may be why | `test_an_empty_answer_that_fails_only_beside_what_runs_left_is_not_verified`, `test_a_test_file_s_answer_gets_a_name_its_tool_runs`, `test_an_answer_its_tool_never_runs_under_its_name_is_not_called_flaky` |
| **The search itself** (generated cases) | | |
| any failure on up to 10 units | 1-minimal: brute force agrees | `test_answer_is_one_minimal_by_brute_force` |
| same search, one run at a time | runs exactly what textbook ddmin runs | `test_runs_exactly_what_a_sequential_ddmin_runs` |
| `-j 1` and `-j 8` | same answer, unless runs write subfolders | `test_parallel_runs_never_change_the_answer`, `test_same_answer_with_one_or_four_jobs` |
| any subset of a diff's changes | same files a reference patcher builds | `test_any_subset_of_edits_matches_a_reference_patch` |
| blocks at every indentation level | lose no byte | `test_blocks_lose_no_byte_at_any_level` |
| `--max-runs`, or Ctrl-C mid-round | stops with the best so far (Ctrl-C: exit 130, no check); never past `--max-runs` runs, first runs and check included, at any `-j` | `test_max_runs_writes_the_best_so_far`, `test_an_interrupt_keeps_the_best_answer_so_far`, `test_max_runs_is_never_passed_with_parallel_jobs`, `test_max_runs_in_diff_stops_after_trust_runs_and_skips_second_search`, `test_max_runs_counts_every_run_the_check_too`, `test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best` |

Each bad input below ends in one sentence, no traceback:

<!-- run bad -->
```
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 -c pass
whittle: tests/fixtures/prices.json passes in all 3 runs, so there is nothing to find
[0.6 s, exit 1]
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/flaky.py counter.txt
the command writes into the folder it runs in (counter.txt), so whittle runs it one at a time; each run sees what the runs before it left, as yours do
whittle: tests/fixtures/prices.json ends in more than one way: exit 1: KeyError: 'session' in <module> (flaky.py:10) | exit 1: TimeoutError: upstream slow in <module> (flaky.py:12) | pass
see `whittle check` for how often each happens, or use --match or --any-failure
whittle: 1 file(s): counter.txt changed while whittle ran (by its runs, by you or by another program); whittle left each as it is
[0.7 s, exit 1]
$ python3 whittle.py diff v0.1 v0.2 -- python3 tests/fixtures/price.py {}
whittle: v0.1 is not a file, a directory or a git revision of the repository here
git says: fatal: Not a valid object name v0.1
[0.4 s, exit 1]
```
<!-- end bad -->

**Break it yourself.** `python3 tests/real/hostile_survey.py` runs our own catalog of hostile inputs, no stand-in for
yours ([full run](docs/runs/survey.txt)):

<!-- run survey -->
```
$ python3 tests/real/hostile_survey.py
...
[538.5 s, exit 0]
```
<!-- end survey -->

## Limits

- Flaky failures are detected (`check`, trust step), not fixed. Raise `--runs` for rare flakes.
- Two bugs sharing exception, masked message and innermost frame, or differing only in input text, are one (`--match` pins one). Unquoted input echoes keep 120 characters.
- Quoted keys up to 40 characters (missing keys: any length) stay; one varying per run looks flaky (`--match` pins it). Slash prose (`int/float`) stays distinct.
- 1-minimal is not minimal: coupled changes both stay. Binary files change whole.
- Links: files copied; folder/junction links skipped; git links and submodules skipped.
- First and last 64 KB per stream plus error lines between. Empty folders skipped; scripts run by interpreter (`sh run.sh`).
- On Windows same-size rewrites keeping old mtime go unseen. Inputs needing neighbours, or commands writing their folder, may run one at a time; git revisions read the current repo root.
- Writing candidates over your own file is opt-in (`--in-place`): an input that fails otherwise both as a copy and beside itself, or that a `{}`-less command reads by its name, stops whittle without it.
- Only the top of the start and input folders is named. What the command writes, including a formatter's rewrite of your input or your old build output, stays as its last run left it. A command whose leftovers decide its next run is judged as its runs leave the folder. A command that rewrites its input in `--in-place` mode stops the search. A hard kill (`taskkill /F`, `SIGKILL`) leaves the backup for the next start.
- Each indent level is a round; unshrinkable inputs cost about four runs per token (`--max-runs` caps it; `shrink` needs 2x `--runs`, `diff` 5x; `-j` affects partial stops; second search can double runs).
- macOS lacks subreaper (detached daemons outlive runs); `SIGKILL` leaves a work folder.
- `KEY=VALUE` breaks multiline values (use `env -0`). `{}` substitutes inside words too. The line check is one-way.

## How AI tools were used

TODO before submission: written by the team at the code walk-through (rule R7).

## Tests

`tests/real/` needs git and network; `tests/fixtures/` holds the broken programs tests run.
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
