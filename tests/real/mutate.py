# Known-bad check for the whittle test suite (instrument-validation rule): plants each mutant in a copy of the repo
# and runs the named test; every line must say CAUGHT. Usage: python tests/real/mutate.py .   (from the repository root)
import glob
import os
import shutil
import subprocess
import sys
import tempfile
USAGE = """usage: python3 tests/real/mutate.py [REPO [NAME ...]]

Plants each known bug in a copy of REPO (default: the current folder, run from the repository root), runs the test that
must catch it, and prints CAUGHT or MISSED for each, then how many were caught. NAME ... runs only the bugs of those
names. MUTATE_DRY=1 only checks that each bug's text is found in the code once and that the planted code compiles, and runs nothing. Exit 1 if any is missed."""
if sys.argv[1:2] in (['-h'], ['--help']):
    print(USAGE)
    sys.exit(0)
repo = sys.argv[1] if sys.argv[1:] else '.'
DRY = os.environ.get('MUTATE_DRY') == '1'
MUTANTS = [
    ('ddmin restarts at n=2', 'n = max(n - 1, 2)', 'n = 2', 'test_granularity'),
    ('fallback not masked', "return cut(mask(' '.join(line.strip() for line in said)), 200)", "return cut(' '.join(line.strip() for line in said), 200)", 'test_plain_output'),
    ('closers not absorbed', "or indent(lines[j]) == level and lines[j].lstrip()[:1] in b')]}'):", "):", 'test_json_blocks'),
    ('kill only the parent', "subprocess.run(['taskkill', '/F', '/T', '/PID'", "subprocess.run(['taskkill', '/F', '/PID'", 'test_kill_tree_ends_a_tree_without_a_job', 'nt'),
    ('rename ignored when building', "files[new if moved else old]", "files[old]", 'test_all_edits_give_bad'),
    ('reverse check runs the answer', '        rest = [edit for edit in self.edits if edit not in answer]\n', '        rest = answer\n', 'test_diff_two_files'),
    ('winner depends on timing', "candidates = iter(candidates)", "candidates = iter(sorted(candidates, key=lambda _: __import__('random').random()))", 'test_answer_does_not_depend'),
    ('no stdin feed', "feed = arg and os.path.isfile(arg)", "feed = False and arg and os.path.isfile(arg)", 'test_stdin_is_fed'),
    ('message left out of the fingerprint', 'return [f"{found[\'any\'] or found[\'usual\']}: {found[\'said\']}"] + more', 'return [f"{found[\'any\'] or found[\'usual\']}"] + more', 'test_pytest_traceback'),
    ('diff without block rounds', "rounds += nested(edits, lambda edit: (edit.added or [b''])[0])", 'rounds += []', 'test_diff_drops_a_whole'),
    ('every line its own hunk', 'if before and (before.slot, before.kind) == (slot, kind) and before.end == start:', 'if False:', 'test_neighbouring_lines'),
    ('quotes pair across words', 'QUOTED = re.compile(r"(?<!\\\\)\\B(?:\'(?:\\\\.|[^\'\\\\\\n])*\'|\\"(?:\\\\.|[^\\"\\\\\\n])*\\")\\B|', 'QUOTED = re.compile(r"(?<!\\\\)(?:\'(?:\\\\.|[^\'\\\\\\n])*\'|\\"(?:\\\\.|[^\\"\\\\\\n])*\\")\\B|', 'test_mask'),
    # property tests (tests/test_properties.py, 2026-12-18 night): each must be caught by a generated case
    ('complements never tried', 'for i in order if n > 2)', 'for i in order if False)', 'test_answer_is_one_minimal_by_brute_force'),
    ('stops one split early', "elif n < size:", "elif n < size - 1:", 'test_answer_is_one_minimal_by_brute_force'),
    ('inserts keep the caller order', 'key=lambda edit: (edit.start, edit.end, edit.at))', 'key=lambda edit: (edit.start, edit.end))', 'test_any_subset_of_edits_matches'),
    ('long blocks lose lines', "groups.append((units[i:j], j - i > 1))", "groups.append((units[i:j][:3], j - i > 1))", 'test_blocks_lose_no_byte'),
    ('cache keys collide', "array.array('q', candidate).tobytes(), digest_size=16)", "array.array('q', candidate).tobytes(), digest_size=1)", 'test_answer_is_one_minimal_by_brute_force'),
    ('archive paths not checked', '    if any(escapes(name) for _, name in blobs):', '    if False:', 'test_revision_with_paths_outside'),
    ('backslash and drive not read', "target = os.path.abspath(os.path.join(root, *parts))", "target = os.path.abspath(os.path.join(root, *[p.replace(chr(92), '_') for p in parts]))", 'test_revision_with_paths_outside'),
    ('drives not refused', "any(os.path.splitdrive(part)[0] for part in parts)", "False", 'test_revision_with_paths_outside'),
    ('every archive refused', "return os.path.commonpath([root, target]) != root", "return True", 'test_revision_with_ordinary_paths'),
    ('nan and inf accepted', "not 0 < args.timeout <= MAX_TIMEOUT", "args.timeout <= 0", 'test_a_bad_number_names'),
    ('words not split at _ and digits', "rb'[A-Za-z]{1,64}|[0-9]{1,64}|\\s+|[^A-Za-z0-9\\s]'", "rb'\\w+|\\s+|[^\\w\\s]'", 'test_a_culprit_between_underscores'),
    ('a run edit leaks (time ignored)', ' or stamp != stamps.get(path):', ' or False:', 'test_a_run_that_changes_its_tree'),
    ('big trees copied for every job', "if not single and runner.fewer_jobs(", "if False and runner.fewer_jobs(", 'test_a_large_tree_gets_fewer'),
    ('progress redrawn on every run', 'elif time.monotonic() - self.drawn_at < 1:', 'elif False:', 'test_a_terminal_gets_one_line'),
    ('Ctrl-C line shown on every draw', '                self.hinted = True  # once: the line stays above the progress line', '                pass', 'test_a_long_search_says_once'),
    ('numbers not masked', "text = NUMBER.sub(lambda m: m[1] or (m[0] if numbers else 'N'), text)", "text = NUMBER.sub(lambda m: m[0], text)", 'test_paths_numbers_addresses'),
    ('NUL-ended dumps read as lines', "if text.endswith('\\0'):", "if False:", 'test_diff_environments_read_from_env_0'),
    ('NUL byte passed to the run', "if '\\0' in key + value:", "if False:", 'test_a_nul_byte_in_an_env_dump'),
    ('file-and-folder candidates run', "if clash and unbuildable(files, good, clash):", "if False:", 'test_a_file_that_becomes_a_folder'),
    # retired 2026-12-19 03:20 UTC as EQUIVALENT (MISSED on batch D, 20261219-0310-batchD-full-mutate.txt): every caller
    # stages GOOD's tree as the seed, a deletion is always one of GOOD's paths, so {**seed, **files} already puts it
    # before any write of a new path, and clear() removes what a run left; the sort stays as insurance
    # ('deletions in tree order', "sorted(changed, key=lambda item: item[1] is not None)", "changed", 'test_a_file_that_becomes_a_folder'),
    ('emptied folders kept', "        if relative not in needed and not any(relative.startswith(g + '/') for g in gone):", '        if False:', 'test_a_folder_whose_files_all_go'),
    ('case ignored in names', 'str.lower if ignores_case(runner.workspace.root) else', 'str.lower if False else', 'test_names_that_differ_only_in_case'),  # caught only where names ignore case
    ('a side with both names is run', '        if both:\n', '        if False:\n', 'test_a_revision_holding_two_names'),  # likewise
    ('no note on an empty answer', '    if not data and checked.verified and not left:  # an answer', '    if False:  # an answer', 'test_a_failure_that_needs_no_input'),
    # fresh-eyes review 2026-12-18 23:18 UTC: one per fix
    ('size left out of the stamp', 'Stamp(info.st_mtime_ns, info.st_size, info.st_ctime_ns,', 'Stamp(info.st_mtime_ns, 0, info.st_ctime_ns,', 'test_a_rewrite_out_of_the_latest_tick_is_seen_by_its_size', 'nt'),
    ('one long wait (Ctrl-C held)', "while concurrent.futures.wait(futures, timeout=1).not_done:", "while concurrent.futures.wait(futures).not_done:", 'test_ctrl_c_is_not_held_up'),
    ('a hang with no timeout is silent', 'if self.timeout is None and not self.waiting_said and', 'if False and', 'test_a_run_with_no_timeout_says'),
    ('the notice under a timeout too', 'if self.timeout is None and not self.waiting_said and', 'if not self.waiting_said and', 'test_a_run_under_a_timeout_says_nothing'),
    ('no exact rename pass', "old = next((g for g in gone if good[g] == bad[path]), None)", "old = None", 'test_a_moved_binary_file'),
    ('renames scored by a diff per pair', "scores = {g: likeness(lines_of[g], new) for g in gone if g in lines_of}", "scores = {g: difflib.SequenceMatcher(None, good[g].splitlines(), bad[path].splitlines(), autojunk=False).ratio() for g in gone if g in lines_of}", 'test_a_folder_rename_pairs_quickly'),
    ('long files diffed line for line', "difflib.SequenceMatcher(None, before, after, autojunk=long)", "difflib.SequenceMatcher(None, before, after, autojunk=False)", 'test_a_long_file_diffs_quickly'),
    ('read-only files kept', '            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)', '            None', 'test_work_folders_go'),
    ('flaky GOOD answered empty', '        if not answer:  # only GOOD', '        if False:  # only GOOD', 'test_good_failing_only_during'),
    ('no timeout hint in diff', "if changes.in_trees and target != 'timeout' else '') + hint(runner, target))", "if changes.in_trees and target != 'timeout' else ''))", 'test_a_timeout_too_short_for_a_diff'),
    ('git missing names the command', "    except FileNotFoundError:\n        raise FileProblem(f'whittle: {spec} is not a file or a directory", "    except ImportError:\n        raise FileProblem(f'whittle: {spec} is not a file or a directory", 'test_a_revision_with_no_git'),
    # coverage 2026-12-19 00:00 UTC: lines no test reached
    ('a run starts while closing', "            if self.closing:\n                raise Stop", "            if False:\n                raise Stop", 'test_no_run_starts_once_whittle_is_closing'),
    ('a run started during close lives', "            if self.closing:  # close() began", "            if False:  # close() began", 'test_a_run_that_starts_while_whittle_closes'),
    ('stopping kills nothing', "for proc in [p for p in self.processes if p.poll() is None]:", "for proc in []:", 'test_ctrl_c_in_the_first_runs'),
    # retired 2026-12-19 fix3 as EQUIVALENT (stage() takes a new folder when a file cannot go (test_a_run_that_locks_its_own_folder_gets_a_new_one), so delete()'s retry only saves the copy); MISSED on 7443a6f
    # ('a read-only file stops the search', "        except PermissionError:  # a run made it read-only", "        except ImportError:  # a run made it read-only", 'test_a_run_that_makes_a_file_read_only'),  # caught only on Windows
    ('the notice counts the whole batch', 'if self.timeout is None and not self.waiting_said and self.oldest_run() > NOTICE:', 'if self.timeout is None and not self.waiting_said and time.monotonic() - min(p.started for p in self.processes) > NOTICE:', 'test_short_runs_one_after_another'),
    ('quoted words masked too (drift)', '            if not (len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner)):', '            if True:', 'test_mask_keeps_short_spaced_quoted_keys'),
    # block ends 2026-12-19 night (/why: the README's "C" had no test; braces on their own line split a function)
    ('a brace alone starts its own block', "                j += 1  # a brace alone on the next line", "                pass  # a brace alone on the next line", 'test_a_brace_on_its_own_line'),
    ('a brace joins a line that ends open', "                    and lines[i].rstrip()[-1:] not in b'[{(,;'):", "                    ):", 'test_an_item_ends_at_its_own_closer'),
    ('a statement takes the brace after it', "not in b'[{(,;'", "not in b'[{(,'", 'test_an_item_ends_at_its_own_closer'),
    ('a block takes every closer after it', "                    break  # its own closing line ends it", "                    pass  # its own closing line ends it", 'test_an_item_ends_at_its_own_closer'),
    ('a cut message reads as whole', "text[:size] + '...'", "text[:size]", 'test_a_cut_message_says_so'),
    ('an empty tree is a traceback', "        if entry:\n            info, name = entry.split(b'\\t', 1)", "        if True:\n            info, name = entry.split(b'\\t', 1)", 'test_an_empty_revision_is_an_empty_tree'),
    ("git's reason left out", "+ (f'\\ngit says: {git_says}' if git_says else ''))", "+ '')", 'test_a_revision_git_cannot_read_says_why'),
    ('\\ names written on Windows', "if os.name == 'nt' else []", "if False else []", 'test_a_name_with_a_backslash'),  # caught only on Windows
    ('stderr merged into stdout', "stdout=out, stderr=err", "stdout=out, stderr=out", 'test_an_error_on_stderr_survives_a_flood_of_error_looking_lines_on_stdout'),
    ('no word on a replaced answer', "    return ' (replacing the file that was there)', before", "    return '', before", 'test_an_earlier_answer_is_replaced'),
    ('no top for --timeout', 'MAX_TIMEOUT = 11 * 24 * 3600', "MAX_TIMEOUT = float('inf')", 'test_a_bad_number_names'),
    ('an unconfirmed shrink says verified', "    if checked.verified:\n        return f'{checked.label}: fails as the target in", "    if True:\n        return f'{checked.label}: fails as the target in", 'test_an_answer_that_does_not_fail_again'),
    ('an unconfirmed diff says verified', '{checked.label if checked.verified else "NOT verified"}', '{checked.label if True else "NOT verified"}', 'test_an_answer_that_does_not_fail_again'),
    ('a folder read as an env dump', "    if os.path.isdir(path):\n        raise FileProblem(f'whittle: {path} is a folder; diff --env", "    if False:\n        raise FileProblem(f'whittle: {path} is a folder; diff --env", 'test_an_env_dump_that_is_a_folder'),
    ('a UTF-16 dump read as UTF-8', "if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):", "if False:", 'test_env_dumps_in_utf16'),
    ('a BOM read as part of a name', "text = raw.decode('utf-8-sig', errors='replace')", "text = raw.decode('utf-8', errors='replace')", 'test_env_dumps_in_utf16'),
    ('no round inside long words', 'kept = self.tokens_and_letters(kept, glue, use_letters, try_chunks', 'kept = self.tokens_and_letters(kept, glue, False, try_chunks', 'test_a_culprit_inside_one_long_word'),
    ('long words split at once', "rb'[A-Za-z]{1,64}|[0-9]{1,64}|", "rb'[A-Za-z]+|[0-9]+|", 'test_a_word_of_a_megabyte'),
    ('no bare pass after the tidy', '        if not self.job.keep_commas and not self.runner.stopped:  # a removal', '        if False:  # a removal', 'test_a_removal_that_fails_only_with_its_comma'),
    ('a stopped search goes on', '        self.stopped = True\n', '        pass\n', 'test_a_removal_that_fails_only_with_its_comma'),
    ('a folder read as a file', "if os.path.isdir(path):\n            raise FileProblem(f'whittle: {path} is a folder; shrink", "if False:\n            raise FileProblem(f'whittle: {path} is a folder; shrink", 'test_shrinking_a_folder'),
    ('long answers printed', '    if not checked.budget_exhausted and (len(data) <= 400 or saved.error):', '    if True:', 'test_a_long_answer_is_saved_not_printed'),
    ('a batch runs past --max-runs', "if k not in cache and len(batch) < min(room, runner.args.jobs):", "if k not in cache and len(batch) < runner.args.jobs:", 'test_max_runs_is_never_passed'),
    ('a device read as a file', "    if os.path.exists(path) and not os.path.isfile(path):", "    if False:", 'test_a_device_or_an_empty_name'),
    ('an empty name read as .', "    if not path:\n        raise FileProblem('whittle: the file name is empty')", "    if False:\n        raise FileProblem('whittle: the file name is empty')", 'test_a_device_or_an_empty_name'),
    ('an empty diff side', "    if not spec:\n        raise FileProblem('whittle: the file name is empty')", "    if False:\n        raise FileProblem('whittle: the file name is empty')", 'test_a_device_or_an_empty_name'),
    ('answer path found after the search', '                      if file.exists() and not (file.is_file() and os.access(file, os.W_OK))]', '                      if False]', 'test_an_answer_path_in_the_way'),
    ('read-only answer path missed', '                      if file.exists() and not (file.is_file() and os.access(file, os.W_OK))]', '                      if file.exists() and not file.is_file()]', 'test_an_answer_path_in_the_way'),
    ('timeout cap past 11 days', "MAX_TIMEOUT = 11 * 24 * 3600", "MAX_TIMEOUT = 1_000_000", 'test_a_bad_number_names_its_option'),
    ('match searched in this process', "            if not self.matches(text):", "            if not self.args.match.search(text):", 'runaway'),
    ('no limit on one search', "                if time.monotonic() - start > MATCH_LIMIT:", "                if False:", 'test_a_runaway_match_pattern'),
    ('Ctrl-C waits for the search', "                if self.closing:\n                    raise Stop from None", "                if False:\n                    raise Stop from None", 'test_ctrl_c_stops_a_runaway'),
    ('helper outlives a killed whittle', "    faulthandler.dump_traceback_later(MATCH_LIMIT + 5, exit=True, file=QUIET)", "    pass", 'test_a_killed_whittle_leaves_no_search_behind'),
    ('only the last 64 KB read', "    return decoded(head, cut_after=True) + '\\n...\\n' + middle + tail", '    return tail', 'test_an_error_before_a_long_dump'),
    ('OverflowError not caught', "        except (re.error, OverflowError, RecursionError) as error:", "        except re.error as error:", 'test_bad_match_patterns'),
    ('--runs without a ceiling', "    if not 1 <= args.runs <= MAX_RUNS:", "    if not 1 <= args.runs:", 'test_a_bad_number_names_its_option'),
    ('--env taken outside diff', "    if args.env and args.mode != 'diff':", "    if False:", 'test_a_bad_number_names_its_option'),
    ('--max-runs taken by check', "    if args.max_runs > 0 and args.mode == 'check':", "    if False:", 'test_a_bad_number_names_its_option'),
    ('junctions entered', '    return stat.S_ISLNK(info.st_mode) or (\n        bool(tag) and tag in (stat.IO_REPARSE_TAG_MOUNT_POINT, stat.IO_REPARSE_TAG_SYMLINK))', '    return stat.S_ISLNK(info.st_mode)', 'test_a_link_to_a_folder'),
    ('.git entered', "        folders[:] = [f for f in folders if f != '.git' and not linked(", "        folders[:] = [f for f in folders if not linked(", 'test_load_a_folder_skips_git'),
    ('batch output misread', "        at = start + size + 1", "        at = start + size", 'test_revision_with_ordinary_paths_loads'),
    ('-j without a ceiling', "    if not 1 <= args.jobs <= MAX_JOBS:", "    if not 1 <= args.jobs:", 'test_a_bad_number_names_its_option'),
    ('line ends shown stripped', '    exact = [line.rstrip() for line in gone] == [line.rstrip() for line in added]', '    exact = False', 'test_a_change_in_line_ends_only_is_shown_quoted'),
    ('quoted words letters only', "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*(?: \\w[\\w.-]*)*')", "KEPT_QUOTE = re.compile(r'[A-Za-z_]+(?: [A-Za-z_]+)*')", 'test_mask'),
    # held-out tester 6 (batches E and F, 2026-12-19)
    ('compiler diagnostic dropped', '        diag = DIAGNOSTIC.match(line)', '        diag = None', 'test_compiler_diagnostic_takes_the_first_error_without_location'),
    ('escapes masked as paths', r"[\w.-]+\\(?!{ESCAPE})|(?<![\w)\]])/|(?<![\w])/(?!\d+(?![\w./\\-]))|\\(?!{ESCAPE}))'", r"[\w.-]+\\|(?<![\w)\]])/|(?<![\w])/(?!\d+(?![\w./\\-]))|\\)'", 'test_mask_keeps_backslash_escapes_and_masks_real_paths'),
    ('--match keeps CRLF', "(self.args.match, text.replace('\\r\\n', '\\n'))", '(self.args.match, text)', 'test_match_handles_crlf_and_multiline_anchors'),
    ('no match says passes', "    if outcomes == {'no match'}:", '    if False:', 'test_match_anchors_work_with_crlf_and_no_match_says_so'),
    ('hidden answer not overwritten', "        f = open(path, 'r+b')", '        raise', 'test_write_file_overwrites_hidden_and_truncates'),
    ('unwritable answer aborts the search', '        with contextlib.suppress(OSError):  # a locked or unwritable answer file never aborts the search', '        if True:', 'test_an_unwritable_answer_file_still_prints_the_answer'),
    ('.git names allowed', "        if part.lower() in ('.git', 'git~1'):", '        if False:', 'test_git_dir_names_are_refused_on_windows'),
    # /why run 3 Q2: KeyError keys that differ in digits or hold a space drifted
    ('quoted keys ASCII only', "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*(?: \\w[\\w.-]*)*')", "KEPT_QUOTE = re.compile(r'[A-Za-z_][\\w.-]*(?: \\w[\\w.-]*)*')", 'test_mask_keeps_keys_in_any_script'),
    ('digits masked inside a kept quoted word', '        kept.append(word)\n        return tag', '        return word', 'test_mask_keeps_digits_in_quoted_words'),
    ('quoted text with a space masked', "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*(?: \\w[\\w.-]*)*')", "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*')", 'test_mask_keeps_short_spaced_quoted_keys'),
    ('a colon in a revision name written', '        if NOT_IN_NAMES.search(part):', '        if False:', 'test_names_windows_cannot_write_are_refused'),
    ('device names written', "        if part.split('.')[0].rstrip(' ').upper() in DEVICES:", '        if False:', 'test_names_windows_cannot_write_are_refused'),
    ('a trailing dot written', "        if part.endswith(('.', ' ')):", '        if False:', 'test_names_windows_cannot_write_are_refused'),
    ('no long-path hint', "        long = os.name == 'nt' and len(str(error.filename or '')) >= 260", '        long = False', 'test_a_path_past_windows_limit_says_so'),
    ('an empty env dump taken', '    if not pairs:', '    if False:', 'test_an_env_dump_with_no_variables_is_one_sentence'),
    ('Python temp names kept', "    (r'\\btmp[a-z0-9_]{8}\\b', '<tmp>'),", "", 'test_mask'),
    ('a missing object parsed as a blob', "        if head[1:2] != [b'blob']:", "        if False:", 'test_an_object_git_cannot_read'),
    # its test runs only on Linux and macOS, so on Windows the mutant would read MISSED
    ('a file against a tree allowed', "    if 'a file' in kinds:", "    if False:", 'test_a_file_against_a_tree_is_refused'),
    ('a name that is a revision too', "if 'a git revision' in kinds and kind != 'a git revision'", "if False and kind != 'a git revision'", 'test_a_file_against_a_tree_is_refused'),
    # retired 2026-12-19 fix3 as EQUIVALENT (clear() is gone: restage() removes every folder the candidate has no file in before writing); MISSED on 7443a6f
    # ('a folder a run made stays', "            if stat.S_ISDIR(info.st_mode) and not linked(at):\n                rmtree(at)", "            if False:\n                rmtree(at)", 'test_a_run_that_swaps_a_file_and_a_folder'),
    # retired 2026-12-19 fix3 as EQUIVALENT (clear() is gone: restage() removes every file not in the candidate before writing); MISSED on 7443a6f
    # ('a file where a folder belongs', "if depth == len(parts) or not stat.S_ISDIR(info.st_mode) or linked(at):", "if depth == len(parts) or linked(at):", 'test_a_run_that_swaps_a_file_and_a_folder'),
    # retired 2026-12-19 fix3 as EQUIVALENT (clear() is gone: restage() removes every link before writing); MISSED on 7443a6f
    # ('a link where a folder belongs', "if depth == len(parts) or not stat.S_ISDIR(info.st_mode) or linked(at):", "if depth == len(parts) or not stat.S_ISDIR(info.st_mode):", 'test_a_run_that_swaps_a_file_and_a_folder'),
    ('links walked in the work folder', '                    if linked(entry.path):\n                        links.append(relative + entry.name)', '                    if False:\n                        links.append(relative + entry.name)', 'test_a_run_that_swaps_a_file_and_a_folder'),
    ('a chained cause left out', "[f'(from {summary(c)})' for c in causes[-1:]]", "[]", 'test_a_chained_exception_names_its_cause'),
    ('colour codes kept', "    text = COLOUR.sub('', text).replace('\\r\\n', '\\n').replace('\\r', '\\n')\n    if inputs is not None:", "    text = text.replace('\\r\\n', '\\n').replace('\\r', '\\n')\n    if inputs is not None:", 'test_colour_codes_are_not_part_of_it'),
    ('CRLF preview printed as is', ":02x}', text.replace('\\r\\n', '\\n'))", ":02x}', text)", 'test_the_answer_on_screen_keeps_its_line_ends'),
    ('blank runs never cut to bytes', "unit.isalnum() or unit.isspace()", "unit.isalnum()", 'test_a_culprit_inside_a_long_run_of_blanks'),
    ('shrink counts its check runs', '          f\'{plural(checked.searched, "run")}{saved.where()}\\n{verdict(checked, runner, saved)}\')', '          f\'{plural(runner.run_count, "run")}{saved.where()}\\n{verdict(checked, runner, saved)}\')', 'test_the_run_count_is_what_found_the_answer'),
    ('a stray mask tag reused', "while tag in text:\n        tag = tag[:-1] + '\\x00>'", "if False:\n        tag = tag[:-1] + '\\x00>'", 'test_mask_keeps_stray_nul_tags_in_the_input'),
    ('links and submodules written', "if kind == b'blob' and mode != b'120000':", "if kind == b'blob':", 'test_a_revision_skips_links_and_submodules'),
    ('an unreadable folder skipped', "def raise_it(error):\n        raise error", "def raise_it(error):\n        pass", 'test_an_unreadable_subfolder_is_one_sentence'),
    ('another drive not refused', "except ValueError:  # on another drive\n        return True", "except ValueError:  # on another drive\n        return False", 'test_a_device_path_on_another_drive_is_refused_on_windows'),  # caught only on Windows
    ('exceptions found by name only (Python)', "    chain = chained or stacked_chain(lines)", "    chain = stacked_chain(lines)", 'test_an_exception_of_any_name_keeps_its_message'),
    ('errors above their frames not read', "    chain = chained or stacked_chain(lines)", "    chain = chained or []", 'test_java_and_node_exceptions_keep_their_messages'),
    ('CRLF hides the chain line', "    text = COLOUR.sub('', text).replace('\\r\\n', '\\n').replace('\\r', '\\n')\n    if inputs is not None:", "    text = COLOUR.sub('', text)\n    if inputs is not None:", 'test_a_chained_cause_survives_windows_line_ends'),
    ('first message line only', "' '.join(line.strip() for line in [rest] + statement[1:] if line.strip())", "rest.strip()", 'test_every_line_of_a_message_counts'),
    ('a count of errors taken as the error', "telling = [i for i in erring if not SUMMARY.search(lines[i]) and ", "telling = [i for i in erring if ", 'test_a_count_of_errors_is_not_the_error'),
    ('a place read as a count', "    r'(?<![\\d:.])\\d+\\s+(?:\\w+\\s+)?(?:error|fail|problem)'", "    r'\\d+\\s+(?:\\w+\\s+)?(?:error|fail|problem)'", 'test_a_count_of_errors_is_not_the_error'),
    ('compiler notes dropped', "Failure([f'{kind}: {message}'] + notes(lines[i + 1:], inputs),", "Failure([f'{kind}: {message}'],", 'test_what_a_compiler_prints_under_its_error_counts'),
    ('copied source line kept', '        if SOURCE_LINE.match(line):\n            idx += 1\n            continue\n', '        if False:\n            idx += 1\n            continue\n', 'test_what_a_compiler_prints_under_its_error_counts'),
    ('a message under a colon left out', "goes_on = lines[at].endswith(':')", "goes_on = False", 'test_a_message_under_a_line_that_ends_in_a_colon_counts'),
    ('exit statuses masked', "|(?P<status>{STATUS.pattern})", "|(?P<status>(?!))", 'test_an_exit_status_in_a_message_is_kept'),
    ('ids without 0x kept', "    (r'(?<![0-9a-z])(?=[0-9a-f]*\\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9a-z])', 'N'),", "", 'test_ids_without_0x_do_not_split_a_failure'),
    ('curly quotes not quoted', "|‘[^’\\n]*’|“[^”\\n]*”|«[^»\\n]*»|`[^`\\n]*`\")", "\")", 'test_curly_quotes_and_backticks_are_quoted_values'),
    ('output read as UTF-8 only', "        return data.decode(locale.getpreferredencoding(False), 'backslashreplace')", "        return data.decode('utf-8', 'backslashreplace')", 'test_output_in_the_windows_code_page_is_read'),
    ('strict fingerprint not compared', '    return same(target, outcome) and whole_alike(\n        target.full, outcome.full, target.full_re, target.unordered, target.exact_echoes) \\\n        or kept_tests(target, outcome, full=True)', '    return same(target, outcome) or kept_tests(target, outcome, full=True)', 'test_an_answer_that_fails_on_another_key_is_searched_again'),
    ('no second search in shrink', '            ended = [probe] + [outcome for outcome, _ in more]\n        return ended, False', '            ended = [probe] + [outcome for outcome, _ in more]\n        return ended, True', 'test_an_answer_that_fails_on_another_key_is_searched_again'),
    ('an answer that fails otherwise is verified', '        self.confirmed = sum(same_in_full(target, outcome) for outcome in ended)', '        self.confirmed = sum(same(target, outcome) for outcome in ended)', 'test_an_answer_whose_whole_error_differs_again_is_not_verified'),
    ('text copied from the input kept', '                if not copied(plain, source, budget):', '                if True:', 'test_strict_masks_text_copied_from_the_input'),
    ('repr escapes not undone', '    return REPR_ESCAPE.sub(', '    return value or REPR_ESCAPE.sub(', 'test_strict_masks_text_copied_from_the_input'),
    ('<str> matches only <str>', "            or '<str>' in target and with_any_quote(target).fullmatch(outcome) is not None)", "            or False)", 'test_same_lets_a_long_quoted_value_shrink'),
    ('a strict fingerprint that changes kept', '    if len({in_full(outcome) for outcome, _ in results}) > 1:', '    if False:', 'test_a_whole_error_that_changes_between_runs_is_not_compared'),
    ('GOOD alike by summary refused', '    if any(same_in_full(target, outcome) for outcome in clean):', '    if any(same(target, outcome) for outcome in clean):', 'test_good_that_fails_alike_only_by_its_summary'),
    ('GOOD alike by summary searched by summary', '    if not strict and any(same(target, outcome) for outcome in clean):  # only whole errors', '    if False:  # only whole errors', 'test_good_that_fails_alike_only_by_its_summary'),
    ("C#'s inner-exception line a statement", "BETWEEN_FRAMES = re.compile(r'\\s+(?:\\.\\.\\. |--- )')", "BETWEEN_FRAMES = re.compile(r'\\s+(?:\\.\\.\\. )')", 'test_other_languages_and_tools_keep_their_message'),
    ('bare error markers taken', 'and not says_only_error(masked[i])\n               and not (names_no_cause(lines[i]) and not detailed(lines, i))]', ']', 'test_generic_last_lines_are_weak'),
    ('localized diagnostics ignored', "    located = [i for i in written if LOCATED.match(lines[i]) and i > after][:1]", "    located = []", 'test_other_languages_and_tools_keep_their_message'),
    ("pytest's E names of usual form only", "(?:(?:^E\\s+|^\\*\\*\\s+\\()(?:\\w+\\.)*(?P<any>[A-Z]\\w*)|", "(?:(?:^E\\s+|^\\*\\*\\s+\\()(?:\\w+\\.)*(?P<any>(?!))|", 'test_pytest_traceback_without_function_names'),
    ('names at the line start only', "(?<![\\w.])(?:\\w+\\.)*(?P<usual>{NAME}))", "^(?:\\w+\\.)*(?P<usual>{NAME}))", 'test_other_languages_and_tools_keep_their_message'),
    ("Elixir's (Name) form missed", "(?:: |\\) )(?P<said>", "(?:: )(?P<said>", 'test_an_elixir_custom_exception_keeps_its_message'),
    ('rc= not a status', "|rc|returncode)", ")", 'test_other_languages_and_tools_keep_their_message'),
    ('ids after _ kept', "(r'(?<![0-9a-z])(?=[0-9a-f]*\\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9a-z])', 'N')", "(r'\\b(?=[0-9a-f]*\\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}\\b', 'N')", 'test_other_languages_and_tools_keep_their_message'),
    ('causes read as the error', "    errors = [n for n, statement in enumerate(statements) if not CAUSE_MARK.match(statement[0])]", "    errors = list(range(len(statements)))", 'test_java_and_node_exceptions_keep_their_messages'),
    ('a log line above an error kept', '    first = err_at[0] if err_at else (named_at[0] if named_at else 0)', '    first = 0', 'test_java_and_node_exceptions_keep_their_messages'),
    ('lower-case names read (Caused by:)', "((?:(?<=\\.)[a-z]|[A-Z_$])[\\w$]*", "([A-Za-z_$][\\w$]*", 'test_java_and_node_exceptions_keep_their_messages'),
    ('chained tracebacks not linked', '            chains[-1].insert(0, block)', '            chains.append([block])', 'test_a_chained_cause_survives_windows_line_ends'),
    ('words copied from the input kept', '        elif len(match[0]) >= 2 and not match[0].isdigit() and source.holds_word(match[0], budget, stems=stems):', '        elif False:', 'test_an_unquoted_echo_of_the_input_is_not_searched_again'),
    ('a run of copied words not one', "(?:{RUN_GAP}{re.escape(slot)})*'", "(?:{RUN_GAP}{re.escape(slot)}){{0}}'", 'test_strict_masks_text_copied_from_the_input'),
    ('a source line read as a frame', "at (?:(?:async|new) )?[^\\s()]+(?: \\[as \\S+\\])? ?\\(|at (?:async )?\\S+:\\d|", "at \\S.*[(:]|", 'test_pytest_traceback_without_function_names'),
    ("a name within a line beats one at a line's start", "first = [m for m in messages if m.start() == 0 or text[m.start() - 1] == '\\n']", 'first = []', 'test_pytest_traceback_without_function_names'),
    ('strict fingerprint cut at 120', 'for line in statement if line.strip()), source, 2000,', 'for line in statement if line.strip()), source, 120,', 'test_strict_keeps_what_the_signature_cuts'),
    ('strict fingerprint: nearest cause only', "[f'(from {masked_in_full(cause)})' for cause in causes]", "[f'(from {masked_in_full(cause)})' for cause in causes[-1:]]", 'test_strict_keeps_what_the_signature_cuts'),
    ('junction tags read on every system', '        bool(tag) and tag in (', '        tag in (', 'test_a_folder_walk_needs_no_windows_only_names'),  # 2026-12-19: crashed every folder walk on Linux/macOS
    ('{} inside a word not named', "    inside = [word for word in runner.cmd if '{}' in word and word != '{}']", "    inside = []", 'test_braces_inside_code_are_named'),  # 2026-12-19
    ('{} alone named too', "    inside = [word for word in runner.cmd if '{}' in word and word != '{}']", "    inside = [word for word in runner.cmd if '{}' in word]", 'test_braces_inside_code_are_named'),  # 2026-12-19
    ('compiler line quadratic', "r'|\\s+\\d+:\\d+\\s+(?P<eslint>error))\\s+(?P<message>\\S(?:.*\\S)?)',", "r'|\\s+\\d+:\\d+\\s+(?P<eslint>error))\\s+(?P<message>\\S.*?)\\s*$',", 'test_a_long_run_of_blanks_takes_no_time'),
    ('a copy of the input: any will do', '        return len(whole.echoes) == len(target.echoes) and all(\n            left(echo, of) for echo, of in zip(whole.echoes, target.echoes))', '        return True', 'test_a_copy_of_the_input_must_be_what_is_left_of_the_targets'),
    ('a copy of the input: any will do (shrink)', '        return len(whole.echoes) == len(target.echoes) and all(\n            left(echo, of) for echo, of in zip(whole.echoes, target.echoes))', '        return True', 'test_an_answer_failing_on_another_key_the_input_names_is_searched_again'),
    ('a copy of the input: any will do (diff)', '        return len(whole.echoes) == len(target.echoes) and all(\n            left(echo, of) for echo, of in zip(whole.echoes, target.echoes))', '        return True', 'test_a_diff_answer_failing_on_another_key_of_the_code_is_searched_again'),
    ('a copy that shrank must be equal', '    rest = iter(whole)\n    return all(char in rest for char in part)', '    return part == whole', 'test_a_copy_of_the_input_must_be_what_is_left_of_the_targets'),
    ('copies left behind by mask', '    return Whole(text if size is None else cut(text, size), echoes)', '    return Whole(text if size is None else cut(text, size), ())', 'test_a_copy_of_the_input_must_be_what_is_left_of_the_targets'),
    ('the input searched without end', '        if budget[0] <= 0:\n            return False', '        if False:\n            return False', 'test_a_big_input_and_a_long_message_stay_quick'),
    ('every search result cached', '            if len(piece) <= 200:\n', '            if True:\n', 'test_a_big_input_and_a_long_message_stay_quick'),
    ('<str> takes any quote with no whole error', '            return target.sig_exact_re.fullmatch(outcome) is not None\n        return outcome == target', '            return target.sig_exact_re.fullmatch(outcome) is not None\n        return same(target, outcome)', 'test_with_no_whole_error_only_the_very_same_fingerprint_will_do'),
    ('no second look at the original', '    if all(in_full(outcome) == in_full(target) for outcome in matching):\n        return True', '    if True:\n        return True', 'test_a_whole_error_that_changes_only_after_the_first_runs_is_dropped_too'),
    ('BAD minus the answer counted by the search', 'sum(same_in_full(self.target, outcome) for outcome in runs))', 'sum(same(self.target, outcome) for outcome in runs))', 'test_a_diff_answer_failing_on_another_key_of_the_code_is_searched_again'),
    ('a log line between frames opens a stack', 'or i and stack[i - 1] and BETWEEN_FRAMES.match(line)', 'or BETWEEN_FRAMES.match(line)', 'test_an_indented_log_line_is_not_a_stack_frame'),
    ('the message rescans its blanks', "r'(?:: |\\) )(?P<said>.*\\S)'", "r'(?:: |\\) )(?P<said>.+?)\\s*$'", 'test_a_long_run_of_blanks_takes_no_time'),
    ('a Python message runs to a blank line', "        if i > start and not (lines[i][:1].isspace() or lines[i - 1].rstrip().endswith(':')", "        if False and i > start and not (lines[i][:1].isspace() or lines[i - 1].rstrip().endswith(':')", 'test_what_python_prints_after_its_message_is_not_part_of_it'),
    ('a field name above its reason left out', '                              or i + 1 < len(lines) and lines[i + 1][:1].isspace() and lines[i + 1].strip()):', '                              or False):', 'test_what_python_prints_after_its_message_is_not_part_of_it'),
    ('a cut at the start read as the code page', '        while skip < min(3, len(text)) and 0x80 <= text[skip] <= 0xBF:', '        while False:', 'test_a_utf8_output_cut_inside_a_character_is_still_utf8'),
    ('a cut at the end read as the code page', 'decode(text, final=not cut_after)', 'decode(text, final=True)', 'test_a_utf8_output_cut_inside_a_character_is_still_utf8'),
    ('two errors shown masked', '        return outcome.printed or cut(', '        return cut(', 'test_an_answer_that_fails_on_another_key_is_searched_again'),
    ('spaced key with digit masked', "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*(?: \\w[\\w.-]*)*')", "KEPT_QUOTE = re.compile(r'[^\\W\\d][\\w.-]*(?: [^\\W\\d][\\w.-]*)*')", 'test_mask_keeps_spaced_keys_with_digits'),
    ('strict masks digits in uncopied keys', "                    if len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner) or len(''.join(plain.split())) < 3 \\\n                            or source.holds(plain, budget) \\\n                            or parts and all(n.isdigit() and n in source.words for n in parts):", '                    if False:', 'test_strict_keeps_the_digits_of_a_quoted_key_not_copied_from_the_input'),
    ('no bracket rounds in shrink', '            bracket_groups = bracket_rounds(cur)', '            bracket_groups = []', 'test_single_line_json_loses_whole_bracketed_parts_in_few_runs'),
    ('leading multi-commas left behind', "DANGLING = re.compile(rb'(?<=[(\\[{])(\\s*)(?:,\\s*)+|,(?=\\s*[,)\\]}])')", "DANGLING = re.compile(rb',(?=\\s*[,)\\]}])|(?<=[(\\[{])(\\s*),')", 'test_commas_left_leading_by_removed_items_are_tidied_in_one_run'),
    ('octal escapes masked as paths', "    rf'|{OCTAL_ESCAPE}'", "    ''", 'test_mask_keeps_octal_consecutive_and_punctuation_escapes'),
    ('consecutive and word-prefixed escapes masked', "    rf'(?:{STRONG_ESCAPE}(?!/)'", "    rf'(?:{STRONG_ESCAPE}(?![\\\\/\\w]|[.-]\\w)'", 'test_mask_keeps_octal_consecutive_and_punctuation_escapes'),
    ('escaped backslash masked as path', "    r'|\\\\(?![/\\w]|[.-]\\w))'", "    r')'", 'test_mask_keeps_octal_consecutive_and_punctuation_escapes'),
    ('escaped quotes break QUOTED', 'QUOTED = re.compile(r"(?<!\\\\)\\B(?:\'(?:\\\\.|[^\'\\\\\\n])*\'|\\"(?:\\\\.|[^\\"\\\\\\n])*\\")\\B|', 'QUOTED = re.compile(r"\\B(?:\'[^\'\\n]*\'|\\"[^\\"\\n]*\\")\\B|', 'test_mask_handles_escaped_quotes_in_quoted_values'),
    ('relative posix paths split failure', "    rf'|(?<![\\w./-])[\\w.-]+/(?:{PATH_SEG}+/{PATH_CHAR}*|{PATH_SEG}+\\.[A-Za-z0-9]{{1,8}}(?![\\w/])))'", "    ')'", 'test_relative_paths_that_change_first_folder_stay_one_failure'),
    ('relative backslash paths split failure', "|(?<![\\w.\\\\-])[\\w.-]+\\\\(?!{ESCAPE})", "", 'test_relative_paths_that_change_first_folder_stay_one_failure'),
    ('eslint stylish not diagnostic', "r'|\\s+\\d+:\\d+\\s+(?P<eslint>error))\\s+", "r'|\\s+\\d+:\\d+\\s+(?P<eslint>(?!x)x))\\s+", 'test_a_linter_takes_the_first_error_without_its_place'),
    ('notes absorbs next linter line', '        if DIAGNOSTIC.match(line) or LINT_LINE.match(line) or BANNER_DIAG.match(line) \\\n', '        if DIAGNOSTIC.match(line) or BANNER_DIAG.match(line) \\\n', 'test_a_linter_takes_the_first_error_without_its_place'),
    ('elixir frames ignored', 'or EX_FRAME.findall(text)[:1]', '', 'test_an_elixir_custom_exception_keeps_its_message'),
    ('elixir named exception missed', "                   r'|^\\*\\*\\s+\\((?:[\\w.]+\\.)*([A-Z]\\w*)\\)(?=\\s|$)')", "                   r'|(?!)()')", 'test_an_elixir_custom_exception_keeps_its_message'),
    ('python message stops at blank line', '        if i > start and i < len(lines) and not lines[i].strip():', '        if False:', 'test_a_python_message_runs_on_past_a_blank_line_in_any_wording'),
    ('late flaky GOOD missed after search', '        if not runner.stopped and (cap is None or runner.run_count < cap) and alike(target, self.attempt([]).outcome):\n            self.good_failed()', '        if False:\n            self.good_failed()', 'test_good_failing_mid_search_after_being_cached_is_called_flaky'),
    ('late flaky GOOD missed under max-runs', '        if checked.verified and (revert.failed or (runner.stopped and len(answer) < len(self.edits))):', '        if False:', 'test_good_failing_mid_search_after_being_cached_is_called_flaky'),
    ('ctrl-c during shrink runs check', '        if runner.interrupted:  # Ctrl-C: exit 130 at once, no check runs\n', '        if False:  # Ctrl-C: exit 130 at once, no check runs\n', 'test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best'),
    ('ctrl-c during diff runs check', '    if checked.interrupted:\n        return job.report_stopped(checked)', '    if False:\n        return job.report_stopped(checked)', 'test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best'),
    ('mode left out of the stamp', 'info.st_ctime_ns,\n                                                          info.st_mode)', 'info.st_ctime_ns,\n                                                          0)', 'test_a_run_that_makes_a_file_read_only_gets_a_writable_copy_back'),
    ('second search runs past max-runs', 'if other is None or runner.stopped or (cap is not None and runner.run_count + runner.args.runs + 1 > cap):', 'if other is None or runner.stopped:', 'test_a_second_search_that_would_run_out_of_runs_is_not_begun'),
    ('kill_tree has no fallback when taskkill fails', '        if done is None or done.returncode:\n            with contextlib.suppress(OSError):\n                proc.kill()', '        if False:\n            with contextlib.suppress(OSError):\n                proc.kill()', 'test_kill_tree_falls_back_when_tree_kill_fails'),
    ('kill_tree waits without timeout', '    with contextlib.suppress(subprocess.TimeoutExpired):\n        proc.wait(5)', '    proc.wait()', 'test_kill_tree_falls_back_when_tree_kill_fails'),
    # round 3 (fix3, 2026-12-19): one per new rule; a fifth field names the only OS whose tests can catch it
    ('runner output taken into a message', '    return line.rstrip() == TRACEBACK or bool(CHAINED.match(line) or TEST_LINE.match(line) or RULE.match(line))', '    return line.rstrip() == TRACEBACK', 'test_a_python_message_runs_on_past_a_blank_line_in_any_wording'),
    ('a FAILED line taken into a message', ' or TEST_LINE.match(line) or RULE.match(line))', ' or RULE.match(line))', 'test_a_python_message_runs_on_past_a_blank_line_in_any_wording'),
    ('message past a blank line unbounded', 'while i < len(lines) and size <= MESSAGE_TAIL and not', 'while i < len(lines) and not', 'test_a_python_message_runs_on_past_a_blank_line_in_any_wording'),
    ('message above a blank line missed', '        above = head_above(lines, stack, start)', '        above = None', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    ('a log line above an error taken', '    if not err_at:  # the message may begin above a blank line', '    if True:  # the message may begin above a blank line', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    # either way: this early break, or the `lo` scan below it (`lo = k + 1` at that marker, no line left to read, `if lo > start: break`),
    # which return the same; 200000 random inputs gave 0 differences (tests/real/.mut-scratch/equiv_head_above.py)
    # ("walk past Node's source line", ' or MARKER.fullmatch(lines[start - 1]):', ':', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    ('pytest E lines after the first lost', '        more = [line[1:] for line in lines[at + 1:bottom + 1]]', '        more = []', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    ('pytest E block head not looked for', '        found = next((m for m in first if top <= bisect.bisect_right(starts, m.start()) - 1 <= at), found)\n', '', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    ("PHP's lines before Stack trace lost", "if lines[n].strip() == 'Stack trace:'), at + 1)", 'if False), at + 1)', 'test_a_message_over_a_blank_line_counts_in_other_languages'),
    ('what a run made stays', '    for relative in links + [path for path in stamps if wanted.get(path) is None]:', '    for relative in []:', 'test_what_a_run_creates'),
    ('racy files trusted by their stamp', '            if since is None or stamp.latest() < since:', '            if True:', 'test_a_rewrite_in_the_same_clock_tick_is_seen_by_its_content'),
    ('GOOD alone sets the copy budget', '    most = len(good.keys() | bad.keys())', '    most = len(good)', 'test_a_small_good_against_a_large_bad_gets_fewer_parallel_runs'),
    ('bad bytes read as U+FFFD', "'backslashreplace')  # `caf\\xe8` were one failure", "'replace')  # `caf\\xe8` were one failure", 'test_output_that_is_not_utf8_keeps_its_bytes_apart'),
    ('skipped links not said', '    for side, paths in skipped.items():\n        if paths:', '    for side, paths in skipped.items():\n        if False:', 'test_links_and_pipes_a_tree_holds_are_said_to_be_skipped'),
    ('env -0 CR LF made LF', "    if text.endswith('\\0'):  # a value is kept as it is", "    text = text.replace('\\r\\n', '\\n')\n    if text.endswith('\\0'):  # a value is kept as it is", 'test_a_value_of_an_env_0_dump_keeps_its_cr_lf'),
    ('check runs on top of max-runs', "        caps.append(user)", '        caps.append(runner.args.max_runs)', 'test_max_runs_counts_every_run_the_check_too'),
    ('a cap below the first runs taken', '    if 0 < args.max_runs < least:', '    if False:', 'test_max_runs_counts_every_run_the_check_too'),
    ('start /b child outlives its run', '    if job is not None:\n        JOBS.end(job)', '    if job is not None:\n        pass', 'test_a_child_that_leaves_its_process_group_is_killed_too', 'nt'),
    ('a run killed before its job outlives whittle', '            JOBS.home()  # Windows', '            pass  # Windows', 'test_a_run_killed_with_whittle_before_it_has_a_job_ends_too', 'nt'),  # 2026-12-20 fix/homejob
    ('the home job never holds whittle', 'if job and not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):', 'if job:', 'test_a_run_killed_with_whittle_before_it_has_a_job_ends_too', 'nt'),
    ('a killed whittle\'s work folder stays', '        sweep()  # first', '        pass  # first', 'test_the_next_whittle_removes_the_work_folder_of_a_killed_one'),  # 2026-12-20 fix/workfolder
    ('setsid child outlives its run', '        self.reaping = as_program and subreaper()', '        self.reaping = False', 'test_a_child_that_leaves_its_process_group_is_killed_too', 'posix'),
    ('SIGTERM not handled', "        for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK', 'SIGINT'):", "        for name in ('SIGINT',):", 'test_sigterm_or_sighup_to_whittle_cleans_up_like_ctrl_c', 'posix'),
    ('a closed stdout crashes', '        if getattr(sys, stream) is None:', '        if False:', 'test_a_closed_stdout_is_no_traceback', 'posix'),
    ('a pipe taken for the answer file', '                      if file.exists() and not (file.is_file() and os.access(file, os.W_OK))]', '                      if file.is_dir() or file.exists() and not os.access(file, os.W_OK)]', 'test_an_answer_path_that_is_a_pipe', 'posix'),
    ('folder modes not given back', '        if relative in needed and modes.get(relative, mode) != mode:', '        if False:', 'test_a_run_that_makes_a_folder_read_only', 'posix'),
    ('a read-only folder kept by rmtree', '        opened(folder)\n', '        pass\n', 'test_folders_a_run_made_read_only_or_unreadable_still_go', 'posix'),
    ('a locked work folder stops the search', '        except OSError:\n            self.folders[ident] = tempfile.mkdtemp(dir=self.root)', '        except ImportError:\n            self.folders[ident] = tempfile.mkdtemp(dir=self.root)', 'test_a_run_that_locks_its_own_folder_gets_a_new_one', 'posix'),
    ('a new line passes the line check', "                if key and compact(key) not in self.seen \\\n", "                if False and compact(key) not in self.seen \\\n", 'test_a_line_the_original_never_printed_fails_and_a_planted_one_still_does'),
    ('a new place passes the line check', '            for place in sorted(places - self.places):', '            for place in []:', 'test_a_place_outside_the_input_must_be_one_the_original_named'),
    ('the first error may be lost', '            lost = [key for key in self.first if key not in keys]', '            lost = []', 'test_an_answer_that_loses_the_first_error_fails'),
    ('no wildcards from the original', '            self.wild = wildcards(varying) if varying else []', '            self.wild = []', 'test_tokens_that_differ_between_the_originals_runs_are_wildcards'),
    ('progress compared', "            masked = mask(PROGRESS.sub('<progress>', plain), self.source, 2000, stems=True)", '            masked = mask(plain, self.source, 2000, stems=True)', 'test_a_runners_progress_and_closing_brackets_are_left_out_but_not_more'),
    ('layout at line ends compared', "            key = ENDS.sub('', ' '.join(PLURAL.sub(r'\\1', masked).split()))", "            key = ' '.join(PLURAL.sub(r'\\1', masked).split())", 'test_a_runners_progress_and_closing_brackets_are_left_out_but_not_more'),
    ('plural -s compared', "            key = ENDS.sub('', ' '.join(PLURAL.sub(r'\\1', masked).split()))", "            key = ENDS.sub('', ' '.join(masked.split()))", 'test_counts_plurals_and_blanks_are_not_new_lines'),
    ('marks under an input copy compared', '                    or MARKS.fullmatch(line) and marks_input:', '                    or False:', 'test_a_compilers_copy_of_the_source_and_its_marks_are_left_out_but_not_more'),
    ('warnings compared', '            warned = (bool(WARNING.match(line))', '            warned = (False', 'test_a_warning_the_answer_gives_is_no_new_line_but_an_error_is'),
    ('no search with every line', '            if lined or not checked.new \\\n', '            if True or not checked.new \\\n', 'test_a_new_line_above_the_same_last_line_is_searched_again'),
    ('a Rust backtrace read as errors', '    if trace:\n        text, trace = text[:trace.start()], text[trace.end():]', '    if False:\n        text, trace = text[:trace.start()], text[trace.end():]', 'test_a_rust_panic_keeps_its_program_place_in_every_form'),
    ('a drive masks the panic place', 'r"((?:[A-Za-z]:)?[^\\s:\\n][^:\\n]*):(\\d+)(?::\\d+)?:", re.M)', 'r"([^\\s:\\n][^:\\n]*):(\\d+)(?::\\d+)?:", re.M)', 'test_a_rust_panic_keeps_its_program_place_in_every_form'),
    ('an aggregate read by its last error', '    said, causes = (aggregate(lines) or chain[0]), chain[1:]', '    said, causes = chain[0], chain[1:]', 'test_every_inner_error_of_an_aggregate_counts'),
    ('a header without its message skipped', '        if header and notes(lines[i + 1:], inputs):  # first error, message under header', '        if False:  # first error, message under header', 'test_a_compiler_error_with_its_message_under_its_header_is_the_first'),
    ("a thread's error left out", '    return (chains[-1] or [[]]) + [chain[0] for chain in sorted(threads, key=thread_order)]', '    return chains[-1] or [[]]', 'test_a_threads_error_printed_before_the_programs_own_counts'),
    ("a driver's line taken for the error", '    real = [i for i in quiet_telling if not WRAPPER.search(lines[i])]', '    real = quiet_telling', 'test_a_drivers_line_over_the_error_is_not_the_error'),
    ('the last error over a driver line', '        real = sorted(real + perl)[:1]', '        real = real[-1:]', 'test_a_drivers_line_over_the_error_is_not_the_error'),
    ('the middle of a long output dropped', '    middle = error_lines_in(file.read(min(size - 2 * KEEP, MIDDLE)))', "    middle = ''", 'test_an_error_line_in_the_middle_of_a_long_output_is_read'),
    ('a recursion read by where it was cut', '    all_frames = recursing(all_frames) or all_frames', '    all_frames = all_frames', 'test_deep_recursion_is_one_failure_however_deep_the_stack_was_cut'),
    ("valgrind's prefix not read", '    grind = memcheck(lines, inputs)', '    grind = None', 'test_valgrinds_error_is_read_under_its_prefix'),
    ("an assertion's numbers masked", '                    key_error=is_key, numbers=asserted)', '                    key_error=is_key, numbers=False)', 'test_what_an_assertion_received_is_part_of_the_whole_error'),
    # probe, so has_room(runner, 1) is insurance; 'no room for the name check' (PROBES = {}) is the caught mutant of 14a
    # ('probe past --max-runs (14a)', '                or not has_room(runner, 1):', '                or False:', 'test_max_runs_holds_when_the_saved_answer_does_not_fail'),
    ('no room for the name check', "PROBES = {'shrink': 1}", 'PROBES = {}', 'test_max_runs_holds_when_the_saved_answer_does_not_fail'),
    ('a raw message lifts the limit (14b)', 'has_missing_key(masked, is_key)', 'has_missing_key(message, is_key)', 'test_a_volatile_quoted_value_does_not_lift_the_message_limit'),
    ('an empty environment made full (14c)', 'env = dict(os.environ if env is None else env,', 'env = dict(env or os.environ,', 'test_an_explicit_empty_environment_stays_empty'),
    ('the input stem not mapped in Lines', "for name in sorted(names | stems, key=len, reverse=True)), re.I)", 'for name in sorted(names, key=len, reverse=True)), re.I)', 'test_the_inputs_name_with_or_without_its_extension_or_in_another_case_is_one_name'),
    ('a folder named like the stem mapped', "('' if name in names else r'|[\\\\/]')", "''", 'test_a_folder_named_like_the_inputs_name_is_a_folder_not_the_input'),
    ('the first failing test may go (11)', 'return how == its_how and any(alike(first, test) for test in kept) \\', 'return how == its_how and True \\', 'test_one_failing_test_is_the_target_and_the_others_may_go'),
    ('a kept test may change (11)', '        and all(any(alike(test, answers) for test in each) for answers in kept)', '        and True', 'test_one_failing_test_is_the_target_and_the_others_may_go'),
    ('kept tests by signature only (11)', "and (not full or whole_alike(test[1], answers[1], exact=getattr(target, 'exact_echoes', False)))", 'and True', 'test_one_failing_test_is_the_target_and_the_others_may_go'),
    ('first test by name, not as reported (11)', "        return Failure(each_test, [], [], [tests[0][0]], 'tests')", "        return Failure(each_test, [], [], [each_test[0][0]], 'tests')", 'test_one_failing_test_is_the_target_and_the_others_may_go'),
    ('own run folders not read: a relative path (4d)', "            text = self._rel_re.sub('', text)", '            text = text', 'test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart'),
    ('own run folders not read: an absolute path (4d)', "            text = self._abs_re.sub('', text)", '            text = text', 'test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart'),
    ('saved name not read (1)', '            text = pattern.sub(lambda m, r=repl: _match_case(m.group(0), r), text)', '            text = text', 'test_the_inputs_saved_name_in_any_spelling_is_no_new_line_and_a_new_one_still_is'),
    ("another's folder not read (4e)", '        own = work_folder_error(text, self.inputs)', '        own = None', 'test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched'),
    ("own root read as another's (4e)", '                elif WORK_DIR_END.match(line[m.end():]):', '                elif False:', 'test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched'),
    ('any folder so named (4e)', '                    if low not in ancestors:', '                    if True:', 'test_a_failure_about_the_inputs_own_folder_named_like_a_work_folder_is_not_whittles'),
    ("trust takes another's folder (4e)", '    if own is not None:', '    if False:', 'test_work_folder_failure_is_refused_before_searching'),
    ("a logger's line starts the error (2)", '    statement = [l for l in lines[start:at] if not is_log_noise(l)]', '    statement = list(lines[start:at])', 'test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay'),
    # was "a logger's lines between frames (2)" in the list as copied: the same job (a logger's line is no part of an error's text), where it is done now
    ("a logger's line under a Python message taken (2)", '        block = lines[start:i][:1] + [l for l in lines[start + 1:i] if l[:1].isspace() or not is_log_noise(l)]', '        block = lines[start:i][:1] + [l for l in lines[start + 1:i] if l[:1].isspace()]', 'test_a_loggers_line_under_a_python_message_is_not_part_of_it'),
    ("a logger's line in the message above a blank line taken (2)", '                statement = [l for l in lines[head:at] if not is_log_noise(l) and not code_frame(l)]\n', '                statement = [l for l in lines[head:at] if not code_frame(l)]\n', 'test_a_loggers_line_between_an_errors_message_and_its_frames_is_not_part_of_it'),
    ("a logger's line is the error line (2)", '    quiet_telling = [i for i in telling if not is_log_noise(lines[i])] or telling', '    quiet_telling = telling', 'test_a_loggers_line_that_looks_like_an_error_is_not_the_error_line'),
    ("a logger's line is the first error (2)", '                    or SUMMARY.search(plain) or is_log_noise(line) or PASS_LINE.match(line) \\\n', '                    or SUMMARY.search(plain) or PASS_LINE.match(line) \\\n', 'test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay'),
    ('a JSON logger word level read as output', '    r\'"level"\\s*:\\s*(?:"(?:trace|debug|info|warn|warning)"|(?:10|20|30|40)\\b)\', re.I', '    r\'"level"\\s*:\\s*(?:"(?:trace|debug|info|warn|warning)"|(?:10|20|30|40))\\b\', re.I', 'test_a_json_loggers_word_level_and_pythons_dashed_format_are_status_lines'),
    ("Python's dashed log format read as output", "    r'|\\d{2}:\\d{2}:\\d{2}(?:[.,]\\d+)?)\\s+(?:\\[[^\\]]+\\]\\s+|-\\s+(?:\\S+\\s+-\\s+)?)?'", "    r'|\\d{2}:\\d{2}:\\d{2}(?:[.,]\\d+)?)\\s+(?:\\[[^\\]]+\\]\\s+|-\\s+\\S+\\s+-\\s+)?'", 'test_a_json_loggers_word_level_and_pythons_dashed_format_are_status_lines'),
    ("javac's copy ends the notes (4)", '                and not SOURCE_LINE.match(line) and CARET_LINE.match(lines[idx + 1]):', '                and False:', 'test_compiler_detail_lines_and_missing_symbol_decide'),
    ('notes at the margin dropped (4)', '        note = NOTE_LINE.match(line)', '        note = None', 'test_compiler_detail_lines_and_missing_symbol_decide'),
    ('a copy with marks compared (4)', '                if words and all(w in self.source.words or not w.isdigit() and self.source.holds(w, budget)\n                                 for w in words):', '                if False:', 'test_compiler_detail_lines_and_missing_symbol_decide'),
    ("a banner's paragraph not read (3)", '                cross_blank = bool(BANNER_DIAG.match(plain) or CMAKE_ERR.match(plain))', '                cross_blank = False', 'test_an_answer_that_keeps_a_banners_heading_alone_loses_the_first_error'),
    ('progress needs a dot (4b)', '|[.EFsSxX]+(?=\\s*\\[\\s*\\d+%\\])|^[EF]+$)(?!\\S)', '|[.EFsSxX]+(?=\\s*\\[\\s*\\d+%\\]))(?!\\S)', 'test_progress_without_dots_and_node_test_bootstrap_frames_are_no_new_lines'),
    ('runs out unsaid (4b)', '        if set_aside is not None and runner.stopped and answer == original:', '        if False:', 'test_second_search_running_out_of_budget_says_what_happened'),
    ("revert's other failure unsaid (4f)", "        if other:\n            return ('so reverting just these ends this failure, though BAD - these fails '", "        if False:\n            return ('so reverting just these ends this failure, though BAD - these fails '", 'test_diff_reports_other_revert_failure_and_prefers_clean_revert'),
    ("a runner's own frames compared (4b)", '            if RUNNER_FRAME.match(line):\n', '            if False and RUNNER_FRAME.match(line):\n', 'test_a_test_runners_own_frames_are_no_new_line'),
    ("the JVM's prefix in the whole error (2)", '    rest = statement[0][first.end():] if first else statement[0]', '    rest = statement[0]', 'test_java_and_node_exceptions_keep_their_messages'),
    ('set order kept (5e)', '    return SET_LITERAL.sub(sort_items, text)', '    return text', 'test_a_set_of_names_printed_in_a_random_order_is_one_failure'),
    # round 7 (merge/r8base): the code the other round-6 build had, ported; each mutant breaks one of its five behaviours
    ('searches run a candidate twice (4g)', 'outcome = self.job.ran((self.job.where(), digest), data)', 'outcome = self.job.attempt(data).outcome', 'test_a_search_again_runs_no_candidate_the_first_search_ran'),
    ('diff searches run a candidate twice (4g)', 'outcome = self.outcome_of(chosen)', 'outcome = self.attempt(chosen).outcome', 'test_a_diff_search_again_runs_no_candidate_the_first_search_ran'),
    ('diff rounds refine every edit again', '    by_hunk = [pieces for group in refined for pieces in group]', '    by_hunk = [refine(edit, good_lines.get(edit.slot)) for group in groups for edit in group]', 'test_a_file_diff_search_again_runs_no_candidate_the_first_search_ran'),
    ('outcomes never remembered (4g)', "        outcome = self.seen.get(key)\n", "        outcome = None\n", 'test_a_search_again_runs_no_candidate_the_first_search_ran'),
    # since 685e1d0 a check that ends unverified leaves the `whittled` name at once (check_on_disk ->
    # leave_whittled_name, wrote = False), and budget_exhausted is set only then, so `moved` cannot change what
    # settle() writes: this one is equivalent; 'a failed check keeps the whittled name' is the caught mutant there
    # ('runs out of runs, file not saved (4b)', "moved=not (checked.interrupted or checked.budget_exhausted))", "moved=not checked.interrupted)", 'test_a_search_again_that_runs_out_of_runs_says_what_it_set_aside'),
    ('a printed set kept in its own order (5e)', "text = PRINTED_SET.sub(lambda m: '{' + ', '.join(sorted(re.findall(SET_ITEM, m[0]))) + '}', text)", "text = PRINTED_SET.sub(lambda m: m[0], text)", 'test_a_set_printed_in_another_order_is_the_same_failure'),
    ("a runner's python frame leaves its source line (4b)", "                    under = len(line) - len(line.lstrip())\n", "                    pass\n", 'test_a_test_runners_own_frames_are_no_new_line'),
    ('a run folder file:// URL not read (4d)', r"(?:\bfile:/*(?=[/\\]|[A-Za-z]:))?{esc}", "{esc}", 'test_whittles_run_folders_read_as_the_inputs_place_in_every_spelling'),
    ('a link to the input not followed (4d)', "    return {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}", "    return {os.path.normcase(os.path.abspath(path))}", 'test_an_input_file_reached_through_a_link_is_still_the_input_by_its_resolved_path'),
    ('a link to the work folder not followed (4d)', "            for root in (self.temp, self.real_temp):\n", "            for root in (self.temp,):\n", 'test_a_run_folder_reached_through_a_link_is_still_the_input'),
    ("the linker's first error not the target (7)", "        link = LINK_ERROR.search(line) or MSVC_LINK.match(line)\n        if link:", "        link = None\n        if link:", 'test_a_linkers_first_error_is_the_target_not_the_drivers_last_line'),
    ("a driver's line alone a strong target (7)", "kind = 'summary' if drivers_only else 'line' if (telling or located)", "kind = 'line' if (telling or located)", 'test_a_drivers_line_alone_is_a_weak_target'),
    ("gcc's where-line over a warning compared (7)", "            if GCC_CONTEXT.match(line) and heads_a_warning(raw_lines, idx):", "            if False:", 'test_gccs_where_line_over_a_warning_is_no_new_line_but_over_an_error_it_is'),
    # files in the user's folder: whittle writes back only the input it wrote over; the first two plant back a
    # put-back of every file at the top of the folders, as whittle found them, written back at its end
    ('files there before written back', "        self.files, self.folders = listing(self.roots, mine)  # before whittle's first run\n", "        self.files, self.folders = listing(self.roots, mine)  # before whittle's first run\n        __import__('atexit').register(lambda kept={p: open(p, 'rb').read() for p in list(self.files)}: [open(p, 'wb').write(d) for p, d in kept.items()])\n", 'test_your_edit_saved_while_the_first_run_goes_is_kept'),
    ('the same, by another whittle', "        self.files, self.folders = listing(self.roots, mine)  # before whittle's first run\n", "        self.files, self.folders = listing(self.roots, mine)  # before whittle's first run\n        __import__('atexit').register(lambda kept={p: open(p, 'rb').read() for p in list(self.files)}: [open(p, 'wb').write(d) for p, d in kept.items()])\n", 'test_another_whittles_candidates_are_never_written_back'),
    ('an edit to the input written over', "                raise OSError(errno.ECANCELED, 'whittle is ending', self.path)\n            if not self.holds_last():", "                raise OSError(errno.ECANCELED, 'whittle is ending', self.path)\n            if False:", 'test_your_edit_to_the_input_while_candidates_run_in_its_place_is_kept'),
    ('one held session stops recovery', "    except OSError as error:\n        why = f'{error.strerror or error}{holders(path)}'", "    except ImportError as error:\n        why = f'{error.strerror or error}{holders(path)}'", 'test_a_killed_session_that_cannot_be_put_back_is_said_and_the_others_recovered'),
    # candidates in the input's place only with --in-place; a command that never sees the input is said
    ('in place without --in-place', '        if not runner.args.in_place:\n            refuse_in_place(how, place)', '        if False:\n            refuse_in_place(how, place)', 'test_without_in_place_whittle_stops_before_writing_in_the_input_s_place'),
    ('diff in place without --in-place', "        if not self.runner.args.in_place:", "        if False:", 'test_without_in_place_a_diff_of_two_files_stops_before_writing_in_bad_s_place'),
    ('no {} with --in-place tries copies first', "    straight = runner.args.in_place and not any('{}' in word for word in runner.cmd)", "    straight = False", 'test_with_in_place_a_command_with_no_braces_shrinks_the_file_it_reads_by_name'),
    ('a new line called failing otherwise', "    if not new:\n        return str(outcome)", "    if True:\n        return str(outcome)", 'test_without_in_place_whittle_stops_before_writing_in_the_input_s_place'),
    ('an empty answer verified by leftovers', "    left = watch.changes() if not data and checked.verified and watch.writes else []", "    left = []", 'test_an_empty_answer_that_fails_only_beside_what_runs_left_is_not_verified'),
    ('a _test file saved where its tool skips it', '            if (self.beside or test_file) and saved.move_to_sibling_name(data, as_long):', '            if self.beside and saved.move_to_sibling_name(data, as_long):', 'test_a_test_file_s_answer_gets_a_name_its_tool_runs'),
    ('a test file run as copies saved under a name its runner cannot import', ' or TEST_FILE.fullmatch(self.name)\n', '\n', 'test_a_test_file_gets_one_answer_name_however_often_whittle_runs'),
    ('a misnamed answer called flaky', "    if saved.misnamed:\n", "    if False:\n", 'test_an_answer_its_tool_never_runs_under_its_name_is_not_called_flaky'),
    # a command that deletes or rewrites the file it reads: every run of the original sees its bytes, kept beside it
    ('a command that changes its input not seen', "        if held == original:\n            self.drop_copy()\n            return False", "        if True:\n            self.drop_copy()\n            return False", 'test_a_command_that_deletes_its_input_finds_the_bug_and_the_input_comes_back'),
    ('the answer check sees what the last run left', "            as_saved()\n            return here(str(self.path), self.alias)", "            return here(str(self.path), self.alias)", 'test_a_command_that_rewrites_its_input_finds_the_bug_and_the_input_comes_back'),
    ('an edit made during the first run written over', "                if untouched:  # someone else's change", "                if False:  # someone else's change", 'test_your_edit_during_the_first_run_of_a_command_that_leaves_its_input_is_kept'),
    ('an odd leftover of a run written over', "                if held is not None:\n                    aside = free_name(", "                if False:\n                    aside = free_name(", 'test_your_edit_while_a_command_that_rewrites_its_input_runs_is_never_lost'),
    ('a changed input left without its original', "        if held == self.whole:\n            return ''", "        if True:\n            return ''",
     'test_ctrl_c_during_the_first_run_keeps_your_edit_and_the_original_beside_it'),  # re-pointed 2026-12-21: the named test's first run ends, so the guard runs and unguarded() is never reached; only a stop during the first run goes without its backup
    ("what the runs leave noted as someone's edit", "                [digest(self.left)] if self.left is not None else [])", "                [])", 'test_a_hard_kill_while_the_command_rewrites_its_input_leaves_it_to_the_next_start'),
    ("diff's BAD not given its bytes again", "        self.guard(self.place)\n", "        pass\n", 'test_a_diff_whose_command_deletes_what_it_reads_leaves_good_and_bad_as_they_were'),
    ("an edit during the second run written over", "                    self.changed = True\n                    self.note()\n                    raise SystemExit(", "                    self.changed = False\n                    self.note()\n                    print(", 'test_your_edit_during_the_second_run_of_a_command_that_rewrites_its_input_stays_in_it'),
    ("the backup deleted on a guess", "                    self.original, self.parked = None, True\n                    self.note()\n", "                    self.original, self.parked = None, True\n                    delete(self.backup)\n", 'test_a_change_only_the_first_run_made_never_costs_the_original'),
    ("a killed whittle's guess put the original over the input", "    if parked:\n        return park(path, backup)[0], True\n", "    if False:\n        return park(path, backup)[0], True\n", 'test_a_killed_whittle_whose_input_holds_someone_elses_change_keeps_both'),
    ("an edit after the last run written over at the end", "            elif self.changed or not self.holds_last():", "            elif self.changed:", 'test_your_edit_after_the_last_run_of_a_command_that_rewrites_its_input_is_kept'),
    ("an input gone at the end left gone", "        if held is None and not os.path.lexists(self.path):  # gone: no edit there to keep", "        if False:", 'test_an_input_a_later_run_deleted_is_back_in_its_place_at_the_end'),
    ("a half backup put at the input", "        if not whole:\n", "        if False:\n", 'test_a_backup_a_kill_cut_short_is_never_put_at_the_input'),
    ("the original put back with whittle's times", "                os.utime(partial, ns=self.times)", "                pass", 'test_a_command_that_deletes_its_input_finds_the_bug_and_the_input_comes_back'),
    ("only the original's runs given its bytes", '            self.runs = GuardedRuns(runner, place)', '            pass', 'test_the_check_on_disk_of_a_command_that_rewrites_its_input_by_name_keeps_the_original'),
    ("the disk check's last run left at the input", "        return probed\n", "        return run\n", 'test_a_command_that_reads_and_rewrites_its_input_by_name_gets_it_back_after_the_check'),
    # the first run of the original, before any backup: a hard kill there, and --runs 1
    ("no copy of the input before its first run", "    place.keep_copy(original)  # a hard kill during the first run, at FILE, loses nothing", "    pass", 'test_a_hard_kill_during_the_first_run_of_a_command_that_rewrites_its_input_loses_nothing'),
    ("a first-run copy never put back", "            if info.get('copy') and not holds(info.get('backup'), info.get('original')):", "            if False:", 'test_an_input_a_kill_left_changed_during_the_first_run_is_back_at_the_next_start'),
    ("a run on a copy taken for the original's", "            if untouched and not at_file:  # a run elsewhere (a copy) tells nothing of FILE\n                return\n", "            pass\n", 'test_one_run_of_a_command_that_rewrites_its_input_puts_it_back_and_blames_no_one'),
    ("an input brought back with the umask's mode", "                    os.chmod(self.path, self.start_mode)", "                    pass", 'test_an_input_brought_back_after_a_run_deleted_it_has_its_own_mode'),
    ("a whole partial backup called half", "            if whole:  # it is the backup (closed first: Windows renames no open file)", "            if False:", 'test_a_whole_backup_a_kill_left_before_its_rename_is_put_back'),
    # test tools: their own cache folders, the width they cut lines to, the names they run
    ('a tool cache forces one run at a time', "                       if os.path.basename(path) not in caches)", "                       if True)", 'test_a_tools_own_cache_folders_leave_the_runs_side_by_side'),
    ('pytest --lf reading its cache ignored', "    if any(word in PYTEST_CACHE_READERS for word in cmd):", "    if False:", 'test_pytests_cache_still_counts_when_the_command_reads_it'),
    ("a line cut elsewhere by a longer name kept", "        target.lines is None\n        or not target.lines.new([outcome.text or '' for outcome in outcomes]))", "        True\n        or not target.lines.new([outcome.text or '' for outcome in outcomes]))", 'test_an_answer_name_that_cuts_the_summary_elsewhere_gets_one_as_long_as_the_input'),
    ("an answer name a later check moves from left behind", "        again = path == self.path  #", "        again = False  #", 'test_an_answer_checked_twice_under_new_names_leaves_none_of_them_behind'),
    ("an answer that imports fine renamed for a new line", '                and (not all_in_full(target, ended) or fits(target, [probe])):', '                and True:', 'test_a_unittest_assertion_with_other_numbers_keeps_the_call_that_made_them'),
    ("a new line every name prints keeps the dotted name", 'if not saved.kept_name and all_in_full(target, [probe]) \\', 'if not saved.kept_name and fits(target, [probe]) \\','test_an_answer_printing_a_new_line_under_any_name_gets_a_name_the_tool_imports'),
    ('a jest answer loses its .test ending', "            return f'{stem[:len(stem) - len(end)]}_{word}{end}'", "            return f'{stem}_{word}'", 'test_a_jest_test_files_answer_keeps_the_ending_jest_looks_for'),
    # alike fix 2026-12-20 (strict-c/alike-fix-brief.md): the input's folder never makes a copy's run fail otherwise
    ("the input's folder kept in a test id (alike)", "        return match[2] if self.leads_to_input(match[1], match[2]) else match[0]", "        return match[0]", 'test_a_test_id_that_names_the_input_reads_as_the_inputs_name'),
    ("any folder read as the input's (alike)", "            found = bool(self.root_name) and", "            found = True or bool(self.root_name) and", 'test_a_test_in_another_file_keeps_its_folder'),
    ("pytest's empty file part left empty (alike)", "            if self.only_name:\n", "            if False:\n", 'test_an_empty_file_part_is_the_input_only_for_one_input_file'),
    ("the input's own folders not read (alike)", "            text = self._own_folder_re.sub('', text)", "            pass", 'test_lines_read_the_inputs_folder_as_nothing'),
    ("Go's panic not read", "    go = go_panic(text, inputs)\n", "    go = None\n", 'test_two_crashes_on_one_line_are_two_failures'),
    ("Go's runtime frame taken", "            if GO_RUNTIME.search(func) or GO_RUNTIME.search(path) or func.startswith('created by '):", "            if False:", 'test_a_go_panic_is_read_by_its_message_and_frame'),
    ('printed maps left in their order', '    text = sorted_maps(text)\n', '', 'test_a_map_printed_in_another_order_is_the_same_failure'),
    ('map items sorted without their values', "'{' + ', '.join(sorted(sorted_maps(item) for item in items)) + '}'", "'{' + ', '.join(sorted(item.split(':')[0] for item in items)) + '}'", 'test_a_map_whose_values_differ_still_differs'),
    ('a quoted , ends a map item', "            i = quoted.end() if quoted else i + 1\n            continue\n", "            i += 1\n            continue\n", 'test_a_map_whose_values_differ_still_differs'),
    ("an arity read as a path", r"|(?<![\w)\]])/|(?<![\w])/(?!\d+(?![\w./\\-]))|", r"|/|", 'test_a_function_named_by_its_arity_keeps_it'),
    ("an arity's number masked", r"|(?<=[A-Za-z_>]/)\d+(?!\w|\.\d))|\d+')", r")|\d+')", 'test_a_function_named_by_its_arity_keeps_it'),
    # fix/timeout-load 2026-12-20 (a busy machine turned search runs into 'timeout'): one per rule of Runner.again
    ('a search run past the timeout counts at once', "            if isinstance(ran, Late):  # past the timeout", "            if False:  # past the timeout", 'test_shrink_on_a_slower_machine_finds_the_small_answer'),
    ('a slower machine not rerun in diff', "            if isinstance(ran, Late):  # past the timeout", "            if False:  # past the timeout", 'test_diff_on_a_slower_machine_finds_the_one_change'),
    ('a hang runs again with a longer timeout', "slow = float('inf') if isinstance(ran, Late) else ran.seconds / max(slowest, 0.001)", "slow = float('inf')", 'test_a_candidate_that_hangs_stays_cheap'),
    ('--timeout times the original again', "\n        runner.timed = (slowest, runner.timeout)  # a search run past it", "\n    runner.timed = (slowest, runner.timeout)  # a search run past it", 'test_a_timeout_given_changes_nothing'),
    ('the yardstick past --max-runs', "        return cap is None or self.run_count + self.promised + runs <= cap", "        return True", 'test_max_runs_counts_the_runs_that_time_the_original'),
    ('each late run times the original itself', "            if self.timeout <= late.limit:  # no other run raised it", "            if True:  # no other run raised it", 'test_shrink_on_a_slower_machine_finds_the_small_answer'),
    ('missing-key words looked for in all the text before each quote', 'm = MISSING_KEY_BEFORE.search(text, after, start)', 'm = MISSING_KEY_BEFORE.search(text, 0, start)', 'test_many_quoted_values_take_no_time'),
    # misreads fix 2026-12-20 (tests/test_captured.py: gcc ASan and dotnet build; tests/test_misreads.py): one per fix
    ('sanitizer access line dropped', "        if access:\n            said += ' ' + access\n", "        if False:\n            said += ' ' + access\n", 'test_gcc_asan_real_output_heap_overflow_is_named'),
    ('sanitizer runtime frame taken as the first', "        ours = [frame for frame in frames if frame[0] and not SANITIZER_RUNTIME.search(frame[0])\n                and not SANITIZER_RUNTIME.search(frame[1] or '') and not SANITIZER_RUNTIME.search(frame[3] or '')]\n", "        ours = [frame for frame in frames if frame[0]]\n", 'test_the_sanitizers_own_frames_and_the_c_library_are_not_the_programs'),
    ('MSBuild project path kept in the message', "            message = project_tail(diag['message']) if diag['paren'] else diag['message']\n", "            message = diag['message']\n", 'test_dotnet_real_output_build_error_is_named'),
    ('MSBuild project name dropped too', "    return line if not found else f'{line[:found.start()].rstrip()} [{base_of(found[1])}]'", "    return line if not found else f'{line[:found.start()].rstrip()}'", 'test_another_project_or_another_error_is_another_failure'),
    # Jest code frame fix 2026-12-20 (tests/test_jest_frames.py, real captures)
    ('a code frame stops the message reader', "            framed = True\n            continue\n", "            framed = True\n            break\n", 'test_a_failed_tobe_keeps_its_values_past_the_code_frame'),
    ('an unnamed message above a code frame dropped', "        return top, False  # above a code frame", "        return nearest  # above a code frame", 'test_a_thrown_error_is_read_though_jest_prints_no_name'),
    ("Jest's diff head masks its numbers", "|[-+] (?:Expected|Received)\\s+[-+] \\d)')", ")')", 'test_a_toequal_diff_is_read_and_its_values_kept_in_the_final_check'),
    # a work folder that starts with / exists only on Linux and macOS (InputScope makes /tmp absolute here: C:\\tmp)
    ('a POSIX work folder tried inside a run of slashes', "\\.\\.)?(?<![/\\\\])[/\\\\]+' if root.startswith(", "\\.\\.)?[/\\\\]+' if root.startswith(", 'test_a_64_kb_run_of_slashes_is_read_in_bounded_time', 'posix'),
    ('file: and a POSIX folder split the slashes', "(?:file:(?:/*(?=[A-Za-z]:)|(?=[/\\\\])))?(?:{", "(?:file:/*(?=[/\\\\]|[A-Za-z]:))?(?:{", 'test_a_64_kb_run_of_slashes_is_read_in_bounded_time', 'posix'),
    ('code frame lines kept in the message', "if not is_log_noise(l) and not code_frame(l)]", "if not is_log_noise(l)]", 'test_a_code_frame_never_becomes_part_of_the_message'),
    ('numbers not compared', "                other = self.other_numbers(text or '')", "                other = ''", 'test_a_go_panic_with_other_indexes_is_searched_again_keeping_them'),
    ('a place in the input read as a number', "messages = [WHERE_OR_WHEN.sub(' ', PLACE.sub(' ', ' '.join(", "messages = [(PLACE.sub(' ', ' '.join(", 'test_a_number_that_says_where_in_the_input_may_change'),
    ("a list item's subscript read as a number", "                           r'|(?<=[\\w\\]])\\[\\d+\\]', re.I)", "                           r'', re.I)", 'test_a_message_of_several_lines_keeps_its_reason'),
    ("a number the original's runs differ in compared", 'if any(number != runs[0][at] and all(run[at] == runs[0][at] for run in runs)', 'if any(number != runs[0][at]', 'test_a_number_that_changes_from_run_to_run_may_change'),
    # the answer and what is said of it (tests/test_answer.py)
    ('no byte round after the comma pass', "                kept = self.tokens_and_letters(kept, b''.join, use_letters)", "                kept = self.tokens_and_letters(kept, b''.join, False)", 'test_a_byte_of_a_long_run_the_comma_pass_freed_goes_too'),
    ('no second pass after the letters', 'if self.runner.stopped or not given_to_letters or len(build(kept)) >= given_to_letters[0]:', 'if True:', 'test_a_token_that_only_becomes_removable_after_the_long_word_shrinks_goes_too'),
    ('candidates that failed otherwise not counted', "        if not alike and outcome not in ('pass', 'no match'):", "        if False:", 'test_candidates_that_failed_another_way_are_counted_on_their_own_line'),
    ('control bytes printed raw', "    return CONTROL.sub(lambda found:", "    return text.replace('\\r\\n', '\\n') if text else CONTROL.sub(lambda found:", 'test_control_bytes_in_the_answer_are_printed_as_codes_and_saved_as_they_are'),
    ('the revert search skips the cache', 'lambda chosen: alike_fin(target, self.outcome_of(chosen))', 'lambda chosen: alike_fin(target, self.attempt(chosen).outcome)', 'test_a_revert_that_is_searched_for_runs_no_candidate_it_ran_before'),
    ('a remembered candidate counted again', "                if key is None or key not in self.slip_seen:", "                if True:", 'test_a_remembered_candidate_asked_about_again_is_counted_once'),
    ('diff counts every question', 'return runner.count_slip(outcome, alike(target, outcome), self.remembered(chosen))', 'return runner.count_slip(outcome, alike(target, outcome))', 'test_diff_counts_a_candidate_it_asks_about_again_once'),
    # pair pass after 1-minimal (tests/test_pair_pass.py)
    ('no pair pass after 1-minimal', '    while 2 < len(units) <= pair_limit:', '    while False:', 'test_coupled_rename_and_import_are_removed_and_verified'),
    # attack-fresh3 Lane A (tests/test_error_lines_more.py): launcher exceptions, runtime stack headers, cargo trailer, Unicode gutters, bun test
    ('launcher exception hides child failure', '        if not _peeled and said and not tests and launcher_only(said, causes, text):', '        if False:', 'test_node_launcher_exception_does_not_hide_esbuild_diagnostic'),
    ('launcher exception type missed', '    return bool(LAUNCHER_TYPE.search(head) or LAUNCHER_HEAD.search(head))', '    return bool(LAUNCHER_HEAD.search(head))', 'test_python_ruby_java_and_execa_launchers_do_not_hide_child_failures'),
    ('generic exception peeled on process status words', '    return bool(LAUNCHER_TYPE.search(head) or LAUNCHER_HEAD.search(head))', "    return bool(LAUNCHER_TYPE.search(head) or LAUNCHER_HEAD.search(head) or ('process' in head and 'failed with status' in head))", 'test_launcher_peel_rejects_log_noise_and_keeps_own_exceptions'),
    ('CommandError and CommandExecutionError treated as launchers', "    r'|ShellCommandFailed|CommandFailed(?:Error|Exception)'", "    r'|(?:Shell)?Command(?:Execution|Failed)?(?:Error|Exception|Failed)'", 'test_non_launcher_command_exceptions_and_messages_are_not_peeled'),
    # back to any `Command failed` after a colon, so a business `Command failed with status FAILED:` peels too
    ('generic Command failed message treated as launcher', r"LAUNCHER_HEAD = re.compile(r'(?:^|(?<![\w.$])Error:\s+)Command failed:|\bCommand failed with (?:exit code \d+|status \(\d+\))')", r"LAUNCHER_HEAD = re.compile(r'(?:^|:\s+)Command failed\b', re.I)", 'test_application_status_exception_is_not_a_launcher'),
    ('launcher peel accepts weak fallback', "                if inner.form == 'diagnostic' or (", '                if True or (', 'test_launcher_exception_stays_when_child_printed_no_failure'),
    ('launcher peel accepts log noise line', "                        inner.form == 'line' and inner.said and not is_log_noise(inner.said[0])", "                        inner.form == 'line' and inner.said", 'test_launcher_peel_rejects_log_noise_and_keeps_own_exceptions'),
    ('launcher peel accepts warning line', "                        and not WARNING_LINE.search(inner.said[0])):", '                        and True):', 'test_launcher_peel_rejects_warning_lines'),
    ('launcher peel drops launcher cause over logged exception', '                    return Failure(inner.said, list(inner.causes) + [said], inner.frames, inner.tests, inner.form)', '                    return inner', 'test_launcher_peel_keeps_launcher_cause_over_earlier_logged_exception'),
    ('bare INFO log line not filtered as noise', "    r'|(?:INFO|DEBUG|TRACE|WARN|WARNING)(?::|\\s+\\S)'", "    r'|(?:INFO|DEBUG|TRACE|WARN|WARNING)(?::|\\s+-\\s|\\s+\\[|\\s+\\S+:)'", 'test_launcher_peel_rejects_log_noise_and_keeps_own_exceptions'),
    ('Ruby launcher frame left behind', 'stack_lines(lines, (FRAME_LINE, RUBY_FRAME_LOC))', 'stack_lines(lines, (FRAME_LINE,))', 'test_python_ruby_java_and_execa_launchers_do_not_hide_child_failures'),
    ('runtime stack header ignored', '    headed = stack_header_failure(lines, inputs) or node_thrown(lines, inputs)\n    if headed:', '    headed = node_thrown(lines, inputs)\n    if headed:', 'test_ghc_callstack_takes_the_message_above_the_header'),
    ('stack header steals named error above', '        if SAID.search(above) or any(', '        if False or any(', 'test_stack_header_defers_to_named_errors_and_native_frames'),
    ('stack header steals native stack frames', '                not LUA_FRAME.match(line) and (FRAME_LINE.match(line) or RUBY_FRAME_LOC.match(line))', '                False', 'test_stack_header_defers_to_named_errors_and_native_frames'),
    # diagnostic above the header (the rest takes the message with its first frame as the place)
    ('generic backtrace drops unparsed heading and frames', '            if any(RLANG_HEAD.match(line) or DIAGNOSTIC.search(line) for line in block):\n                return None', '            if any(RLANG_HEAD.match(line) or DIAGNOSTIC.search(line) for line in block):\n                pass', 'test_generic_backtrace_with_unparsed_frames_defers_to_base_reader'),
    ('GHC runtime frames taken over user frame', '        user = [f for f in ghc if not GHC_RUNTIME.search(f[3]) and not GHC_RUNTIME.search(f[1])]', '        user = ghc', 'test_ghc_callstack_takes_the_message_above_the_header'),
    ('Lua stack frame ignored', '    lua = [m.groups() for line in below for m in (LUA_FRAME.match(line),) if m]', '    lua = []', 'test_other_runtimes_with_stack_headers_take_the_message_above'),
    ('stack header file prefix kept', "        first = STACK_MSG_PREFIX.sub('', raw_said[0], count=1).strip()", '        first = raw_said[0].strip()', 'test_ghc_callstack_takes_the_message_above_the_header'),
    ('cargo trailer shadows non-panic error', "|non-zero exit|process didn't exit successfully\"", '|non-zero exit"', 'test_cargo_driver_trailer_does_not_shadow_non_panic_error_and_alone_is_weak'),
    ('Rust panic beaten by earlier error', '    if panic:\n        found = rust_panic(lines, place)', '    if False:\n        found = rust_panic(lines, place)', 'test_cargo_driver_trailer_does_not_shadow_rust_panic'),
    ('Rust panic cut off by wrapper words', '    while end < len(lines) and lines[end].strip() and not RUST_PANIC_END.match(lines[end]):', '    while end < len(lines) and lines[end].strip() and not WRAPPER.search(lines[end]):', 'test_rust_panic_keeps_message_containing_wrapper_words'),
    ('Rust panic swallows cargo trailer', '    while end < len(lines) and lines[end].strip() and not RUST_PANIC_END.match(lines[end]):', '    while end < len(lines) and lines[end].strip():', 'test_rust_panic_keeps_message_containing_wrapper_words'),
    # line as payload (PAYLOAD_TRAILER); the three mutants below break the stop the same way as before
    ('colon error swallows driver trailer', '            and not (indent(lines[end]) <= base and DRIVER_TRAILER.match(lines[end])\n                     and not (end == at + 1 and PAYLOAD_TRAILER.match(lines[end]))) \\', '            and True \\', 'test_cargo_driver_trailer_does_not_shadow_non_panic_error_and_alone_is_weak'),
    ('wrapper stop cuts indented continuation', '            and not (indent(lines[end]) <= base and DRIVER_TRAILER.match(lines[end])\n                     and not (end == at + 1 and PAYLOAD_TRAILER.match(lines[end]))) \\', '            and not WRAPPER.search(lines[end]) \\', 'test_error_line_keeps_indented_continuation_with_wrapper_words'),
    ('unanchored wrapper stop cuts same-indent continuation', '            and not (indent(lines[end]) <= base and DRIVER_TRAILER.match(lines[end])\n                     and not (end == at + 1 and PAYLOAD_TRAILER.match(lines[end]))) \\', '            and not (indent(lines[end]) <= base and WRAPPER.search(lines[end])) \\', 'test_error_line_keeps_same_indent_continuation_with_wrapper_words'),
    ('Unicode source bar not skipped', "BAR = r'[|\\u2502\\u2503\\u2551]'", "BAR = r'[|]'", 'test_unicode_box_drawing_gutter_is_skipped_like_ascii'),
    ('Unicode gutter marker not skipped', "GUTTER = re.compile(r'\\s*[|\\u2502\\u2503\\u2551\\u2575\\u2577\\u00b7][\\s^~\\u2500\\u2501\\u252c\\u2534\\u2570\\u2514-]*')", "GUTTER = re.compile(r'\\s*\\|[\\s^~-]*')", 'test_unicode_box_drawing_gutter_is_skipped_like_ascii'),
    ('bun test suite not read', '                   jest_vitest_failures, bun_test_failures, mocha_failures, go_test_failures,', '                   jest_vitest_failures, mocha_failures, go_test_failures,', 'test_bun_test_reader_names_each_failing_test_and_its_error'),
    ('bun test bracket microsecond duration kept', "r'\\s*(?:\\(\\d+(?:\\.\\d+)?\\s*(?:ms|s|µs|us|ns)\\)|\\[<?\\s*\\d+(?:\\.\\d+)?\\s*(?:ms|s|µs|us|ns)\\])\\s*$'", "r'\\s*(?:\\(\\d+(?:\\.\\d+)?\\s*(?:ms|s|µs|us|ns)\\)|\\[<?\\s*\\d+(?:\\.\\d+)?\\s*(?:ms|s)\\])\\s*$'", 'test_bun_test_multi_failures_durations_and_kept_tests'),
    # Lane C: honest stops, internal caps, and stdin / disk-read checks (tests/test_honest_stops.py)
    ('internal cap blames --max-runs in shrink', "ran_out(checked.budget_exhausted, checked.internal_limit, checked.max_runs,\n                                          runner.args, 'shrink the input',", "ran_out(checked.budget_exhausted, None, checked.max_runs,\n                                          runner.args, 'shrink the input',", 'test_stricter_search_internal_cap_does_not_blame_max_runs'),
    ('large --max-runs hides internal cap', '    return user is None or internal <= user', '    return user is None', 'test_stricter_search_internal_cap_wins_over_large_max_runs'),
    ('internal cap blames --max-runs in diff', "ran_out(checked.budget_exhausted, checked.internal_limit, checked.max_runs, runner.args,\n                       'reduce the changes',", "ran_out(checked.budget_exhausted, None, checked.max_runs, runner.args,\n                       'reduce the changes',", 'test_diff_stricter_search_internal_cap_does_not_blame_max_runs'),
    ('clean-revert search prints stopped early', '        if not quiet:\n            print(stopped_early_line(runner, isinstance(stop, KeyboardInterrupt)))', '        if True:\n            print(stopped_early_line(runner, isinstance(stop, KeyboardInterrupt)))', 'test_diff_clean_revert_cap_does_not_print_stopped_early'),
    ('empty answer skips disk-read check', '            checked.disk_checked, checked.ignored_input, checked.disk_flaky, checked.disk_error = (\n                reads_original(place.probing(run_answer), place, data, self.target, runner)\n            )', '            checked.disk_checked, checked.ignored_input, checked.disk_flaky, checked.disk_error = (\n                False, None, None, None\n            )', 'test_shrink_without_placeholder_reading_file_from_disk_is_not_verified'),
    ('stdin mode not noticed at start', '        if uses_stdin(runner):\n            print("no `{}` in the command, so whittle sends the input on stdin")\n        place.keep_copy(', '        if False:\n            print("no `{}` in the command, so whittle sends the input on stdin")\n        place.keep_copy(', 'test_shrink_without_placeholder_says_input_goes_to_stdin'),
    ('stdin mode not noticed in hint', "    if uses_stdin(runner):\n        name = os.path.basename(runner.args.inputs[-1])", "    if False:\n        name = os.path.basename(runner.args.inputs[-1])", 'test_diff_single_files_without_placeholder_says_input_went_to_stdin'),
    ('timeout target skips disk-read check', '        if (self.original and (checked.verified or checked.weak) and not self.in_place\n                and (not data or uses_stdin(runner)) and has_room(runner, 1)):', "        if (self.original and (checked.verified or checked.weak) and not self.in_place\n                and self.target != 'timeout' and (not data or uses_stdin(runner)) and has_room(runner, 1)):", 'test_timeout_target_reading_disk_is_not_verified'),
    ('timeout target skips stdin hint', "    if uses_stdin(runner):\n        name = os.path.basename(runner.args.inputs[-1])", "    if uses_stdin(runner) and target != 'timeout':\n        name = os.path.basename(runner.args.inputs[-1])", 'test_timeout_target_in_stdin_mode_includes_stdin_hint'),
    ('a bare line number not compared', "    if not pointed_alike(target, outcome):\n        return False\n    if target.full is None:", "    if target.full is None:", 'test_a_message_that_names_only_a_line_keeps_the_place_it_names'),
    ("another file's line number kept", "    if any(inputs is None or not inputs.is_input(name) for line in said for name in FILE_NAMED.findall(line)):", "    if False:", 'test_a_line_number_of_another_file_named_in_the_message_holds_nothing'),
    ('a line with no word passes', "or outcome.pointed not in (None, PAST_END) and outcome.pointed <= target.pointed)",
     "or outcome.pointed is None or outcome.pointed != PAST_END and outcome.pointed <= target.pointed)",
     'test_a_json_error_at_a_line_still_shrinks_and_verifies'),  # re-pointed 2026-12-21: ae91e45 rewrote the line (PAST_END now matches only at the same N)
    ('non-empty stdin answer skips disk-read check', "            and (not data or uses_stdin(runner)) and has_room(runner, 1)):", "            and not data and has_room(runner, 1)):", 'test_stdin_non_empty_answer_depending_on_disk_is_not_verified'),
    ('clean-revert cap stop unsaid', '        if not runner.interrupted and (stopped or no_room):', '        if False:', 'test_diff_clean_revert_cap_says_search_stopped'),
    ('clean-revert max-runs stop misreported', '        if (not internal or no_room) and self.args.max_runs:', '        if False:', 'test_diff_clean_revert_cap_says_search_stopped'),
    ('disk advice kept after disk probe passed', '        elif disk_checked:\n            text += (f"\\nno `{{}}` in the command, so whittle sent candidates on stdin rather than "', '        elif False:\n            text += (f"\\nno `{{}}` in the command, so whittle sent candidates on stdin rather than "', 'test_shrink_stdin_hint_drops_disk_advice_after_probe_passes'),
    ('discarded answer overwrites existing answer file', "    if checked.ignored_input is not None and not data:", "    if checked.ignored_input is not None and not saved.replaced:", 'test_discarded_non_answer_keeps_existing_answer_file_and_says_not_saved'),
    ('internal cap ignores active --match', "            if args.match:\n                advice += ' (or use --any-failure instead if any non-zero exit counts)'", "            if False:\n                advice += ' (or use --any-failure instead if any non-zero exit counts)'", 'test_internal_cap_with_match_does_not_suggest_match'),
    ('shrink stdin hint missing', '        elif disk_checked:\n            text += (f"\\nno `{{}}` in the command, so whittle sent candidates on stdin rather than "\n                     f"by path: if the command reads {name} by path, pass `{{}}`")', '        elif disk_checked:\n            pass', 'test_shrink_empty_answer_hint_explains_stdin_mode'),
    ('diff stdin mode not noticed at start', '        if uses_stdin(runner):\n            print("no `{}` in the command, so whittle sends the input on stdin")\n        changes.first()', '        if False:\n            print("no `{}` in the command, so whittle sends the input on stdin")\n        changes.first()', 'test_diff_stdin_start_line_and_folder_diff_silent'),
    ('flaky pass suggests --match and --any-failure', "            if always_failed and not args.match and not args.any_failure:\n                advice += ', or use --match or --any-failure'", "            if True:\n                advice += ', or use --match or --any-failure'", 'test_flaky_advice_never_suggests_useless_or_given_flags'),
    ('1 byte prints as 1 bytes', "    return singular if count == 1 else (many or singular + 's')", "    return many or singular + 's'", 'test_singular_counts_use_singular_nouns'),
    ('1 run passes prints all 1 runs', "    runs_said = '1 run' if args.runs == 1 else f'all {args.runs} runs'", "    runs_said = f'all {args.runs} runs'", 'test_singular_counts_use_singular_nouns'),
    ('blocked disk probe still verifies', "        return False, None, None, f'could not move {name} aside: {error.strerror or error}'", "        return False, None, None, None", 'test_disk_probe_cannot_move_original_aside_is_not_verified'),
    ('disk probe empties instead of writing answer', "        place.write(data)\n    except OSError as error:\n        return False, None, None, f'could not write {name}: {error.strerror or error}'\n    probe = run_once().outcome", "        place.write(b'')\n    except OSError as error:\n        return False, None, None, f'could not write {name}: {error.strerror or error}'\n    probe = run_once().outcome", 'test_stdin_answer_working_on_disk_too_is_verified'),
    ('single flaky probe pass blames disk', "    again = run_once().outcome\n    if alike(again):\n        return True, None, probe, None", "    again = run_once().outcome\n    if False:\n        return True, None, probe, None", 'test_flaky_disk_probe_does_not_blame_disk'),
    ('disk probe blames disk without confirming original', "    if alike(run_once().outcome):\n        return True, probe, None, None", "    if True:\n        return True, probe, None, None", 'test_flaky_disk_probe_does_not_blame_disk'),
    ('non-empty disk refusal says emptying', '            if checked.answer:\n                return (f"NOT verified: no `{{}}` in the command, so whittle sent candidates on stdin, "\n                        f"but putting the answer in place of {name} on disk changed the failure "', '            if False:\n                return (f"NOT verified: no `{{}}` in the command, so whittle sent candidates on stdin, "\n                        f"but putting the answer in place of {name} on disk changed the failure "', 'test_unwritable_answer_disk_probe_message_matches_action'),
    # a hard kill mid-write leaves an empty input place (tests/test_places.py)
    ('an empty file left by a kill kept as an edit', '    if held and not same and digest(held) not in written:', '    if held is not None and not same and digest(held) not in written:', 'test_an_empty_file_left_by_a_kill_mid_write_is_not_kept'),
    # a file in the sessions folder that is not a session of whittle's (tests/test_places.py)
    ('a session holding other JSON stops every start', "    if not isinstance(info, dict):  # a list, a string, null: not a session of whittle's", '    if False:', 'test_a_session_file_holding_other_json_never_stops_a_start'),
    ("a running whittle's input copy taken for a session", "(keep_copy), not a session\n        names = sorted(name for name in os.listdir(SESSIONS) if name.endswith('.json'))", '(keep_copy), not a session\n        names = sorted(os.listdir(SESSIONS))', 'test_a_running_whittle_s_copy_of_its_input_survives_another_start'),
    # Lane C round 3 (fix/timeout-load of the probe, 2026-12-20): one per rule (tests/test_honest_stops.py)
    ('a slow probe run counts as timeout at once', '    probe = run_once().outcome', '    probe = run_answer().outcome', 'test_slow_probe_run_on_a_busy_machine_still_verifies'),
    ('probe confirm ran out of runs says verified', "        return False, None, None, (f'{changed}, and '\n                                   f'--max-runs {runner.args.max_runs} ran out before whittle '\n                                   'could confirm it')", '        return True, None, None, None', 'test_max_runs_ran_out_during_the_disk_probe_says_what_it_saw'),  # LOW-2/LOW-3: the reachable ran-out arm (after the retry); the arm before the retry is unreachable from the CLI (a plain check leaves the probe under the cap)
    ('a blamed disk discards a right answer', '    if checked.ignored_input is not None and not data:', '    if checked.ignored_input is not None:', 'test_disk_blamed_on_flaky_probe_runs_keeps_a_non_empty_answer'),  # LOW-1: only an empty answer is bogus
    ('probe write failure says verified', "        place.write(data)\n    except OSError as error:\n        return False, None, None, f'could not write {name}: {error.strerror or error}'\n    probe = run_once().outcome", "        place.write(data)\n    except OSError as error:\n        return True, None, None, None\n    probe = run_once().outcome", 'test_disk_probe_cannot_write_in_place_is_not_verified'),  # LOW-2's write arm, covered by fault injection (no CLI way to fail that one write)
    # Lane A round 4 (review 3): one per new rule (tests/test_error_lines_more.py)
    ('logged exception taken as the failure', "                if inner.form == 'exception' and (not logged_exception(peeled, inner.said)", "                if inner.form == 'exception' and (True", 'test_logged_exception_above_a_silent_child_is_not_the_failure'),
    ('a stack logged earlier is the place', '        frames = frames_under(lines, said, inputs) or frames', '        pass', 'test_logged_exception_above_a_silent_child_is_not_the_failure'),
    ('payload under a colon read as a trailer', "PAYLOAD_TRAILER = re.compile(r'^\\s*(?:npm (?:ERR!|error)|(?:error:?\\s+)?Command failed)', re.I)", "PAYLOAD_TRAILER = re.compile(r'(?!x)x', re.I)", 'test_colon_error_keeps_command_failed_and_npm_payload_lines'),
    ('a bare Node head always a launcher', '    return bool(NODE_CHILD_PROCESS.search(text)) or not all(', '    return True or not all(', 'test_node_apps_own_command_failed_error_is_not_a_launcher'),
    ('generic frames dropped again', '            frames = [generic_frame(line.strip(), inputs) for line in below if HAS_WORD.search(line)][:1]', '            frames = []', 'test_generic_stack_trace_keeps_message_and_first_frame_as_place'),
    ('a child crash after a log line taken as handled', '    if not statement or not isinstance(statement[0], str) or not launcher:', '    if True:', 'test_a_childs_own_crash_after_a_log_line_is_its_failure'),
    # a3-mask (tests/test_masking_words.py): what counts as copied from the input
    ('one-char quoted token copied', '    if len(solid) < 2:\n        return False', '    if not solid:\n        return False', 'test_one_char_quoted_punctuation_is_not_copied'),
    ('two-char punctuation operator copied', '        return len(solid) >= 3 and source.holds(plain, budget)', '        return source.holds(plain, budget)', 'test_short_punctuation_operators_are_not_copied'),
    ('one-letter unquoted word copied', '        elif len(match[0]) >= 2 and not match[0].isdigit() and source.holds_word(match[0], budget, stems=stems):', '        elif not match[0].isdigit() and source.holds_word(match[0], budget, stems=stems):', 'test_one_letter_unquoted_word_is_not_copied'),
    ('word matched inside identifier', '        if not self.blobs or len(word) < 3:\n            return False', '        return self._search(word, self.text, budget)', 'test_word_inside_identifier_is_not_copied'),
    ('plural asymmetric with input word', "            masked = mask(PROGRESS.sub('<progress>', plain), self.source, 2000, stems=True)", "            masked = mask(PROGRESS.sub('<progress>', plain), self.source, 2000, stems=False)", 'test_plural_line_stays_equal_when_input_holds_singular_or_plural_word'),
    ('lines ignores copied echoes', '                        and not self._echoes_ok(compact(key), key.echoes):', '                        and False:', 'test_lines_checks_copied_echoes_against_original'),
    # a3-mask fix round (tests/test_masking_words.py)
    ('short or piece quote masked as number or path', "                    if len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner) or len(''.join(plain.split())) < 3 \\\n                            or source.holds(plain, budget) \\\n                            or parts and all(n.isdigit() and n in source.words for n in parts):", '                    if len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner):', 'test_a_short_quoted_value_or_a_piece_of_an_input_token_is_compared_to_the_letter'),
    ('a word cut short remains of the copy', '        return split_long and len(its) > SPLIT_LONGER and INPUT_WORD.fullmatch(unit) is not None \\\n            and in_order(unit, its)', '        return in_order(unit, its)', 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    ('data runs searched as source', '(LONG_RUN if is_source else SPLIT_RUN)', 'LONG_RUN', 'test_pieces_of_long_runs_count_as_copied_only_where_the_letters_round_splits_them'),
    ('shrink does not say whether the input is source', '        runner.source = Source(decoded(original), self.is_source)', '        runner.source = Source(decoded(original))', 'test_shrink_cuts_a_quoted_culprit_out_of_a_long_data_token'),
    ("every line's echoes checked", '        return bool(_is_error_start(plain) or ck in self.first', '        return bool(True or _is_error_start(plain) or ck in self.first', 'test_an_ordinary_line_may_echo_other_input_text'),
    ("a program's message about its input not checked", "                    or plain.startswith('<input>:') and not GCC_CONTEXT.match(plain))", '                    or False)', 'test_an_ordinary_line_may_echo_other_input_text'),
    ('a computed number read as copied', '    if all(word.isdigit() for word in words):', '    if not words:', 'test_a_number_the_program_computed_is_no_copy_of_the_input'),
    ('blanks counted as characters of a copy', "    solid = ''.join(plain.split())  # what is left without the blanks", '    solid = plain.strip()  # what is left without the blanks', 'test_two_punctuation_characters_with_a_blank_between_are_no_copy'),
    ("a compiler's suggestion compared", '                or (SUGGESTION.match(line) and under_gutter(raw_lines, idx))', '                or (False and under_gutter(raw_lines, idx))', 'test_a_source_line_the_input_echoes_shrinks_with_it'),
    ('a shrunk word of a source line read as new', 'w in self.source.words or not w.isdigit() and self.source.holds(w, budget)', 'w in self.source.words', 'test_a_source_line_the_input_echoes_shrinks_with_it'),
    ('a number of a source line read as a piece', 'w in self.source.words or not w.isdigit() and self.source.holds(w, budget)', 'w in self.source.words or self.source.holds(w, budget)', 'test_a_source_line_the_input_echoes_shrinks_with_it'),
    ("gcc's shrunk function name read as new", "plain_key = QUOTED.sub(lambda m: '<in>' if self.source.holds(m[0][1:-1], budget) else m[0], plain)", 'plain_key = plain', 'test_a_source_line_the_input_echoes_shrinks_with_it'),
    # a3-mask round 2 (tests/test_masking_words.py; the name rule's 'n/a' case is test_core's)
    ('shrunk short quote not matched to target copy', "    if '<in>' not in target or not QUOTED.search(whole):", '    if True:', 'test_a_short_quoted_value_matches_when_it_is_what_is_left_of_the_targets_copy'),
    ('lines rejects shrunk short quote', '                    matched_ck = self._match_in_key(key)', '                    matched_ck = None', 'test_a_short_quoted_value_matches_when_it_is_what_is_left_of_the_targets_copy'),
    ('composed input numbers masked to N', '                            or parts and all(n.isdigit() and n in source.words for n in parts):', ':', 'test_a_quoted_value_made_of_input_numbers_is_compared_to_the_letter'),
    ('merged echo before shrunk quote not matched', "SLOT_RUN = rf'(?:<in>|{QUOTED.pattern})(?:{SLOT_GAP}(?:<in>|{QUOTED.pattern}))*'", "SLOT_RUN = rf'(?:<in>|{QUOTED.pattern})'", 'test_a_quoted_list_of_input_numbers_may_shrink_to_some_of_them'),
    ('a name that lost a letter word remains of it', "    return INPUT_WORD.findall(part) == INPUT_WORD.findall(whole) and LEAD.match(part)[0] == LEAD.match(whole)[0]", "    return set(INPUT_WORD.findall(part)) <= set(INPUT_WORD.findall(whole)) and LEAD.match(part)[0] == LEAD.match(whole)[0]", 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    ('a name inside a longer copy read word by word', '            units.append(m[0])', '            units.extend(INPUT_WORD.findall(m[0]))', 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    ('two one-letter words read as a name', '    return LETTER_WORD.search(joined) is not None and (len(words) >= 3 or any(len(word) >= 2 for word in words))', '    return LETTER_WORD.search(joined) is not None', 'test_an_empty_quoted_value_is_no_echo_of_the_input'),
    ('unordered match of a shrunk quote crashes', '            target, whole = Whole(canon_sets(target), target.echoes), Whole(canon_sets(whole), whole.echoes)', '            target, whole = canon_sets(target), canon_sets(whole)', 'test_a_short_quoted_value_matches_when_it_is_what_is_left_of_the_targets_copy'),
    # a3-mask round 3 (tests/test_masking_words.py): a short quoted value that holds a word
    ('a short value with a word read like any copy', "    if literal_word is not None and part != whole and not literal_remains(part, whole, *literal_word):", '    if False:', 'test_a_short_value_that_holds_a_word_of_the_copy_is_another_value'),
    ('a short value with a word may lose the ends of the copy', "    if part[:1] != whole[:1] or part[-1:] != whole[-1:]:\n        return False\n    items = iter(", '    items = iter(', 'test_a_short_value_that_holds_a_word_of_the_copy_is_another_value'),
    ('a short value with a word may lose a word of an item', "    return all(any(item == its for its in items) for item in LIST_ITEM_GAP.split(part) if item)", '    return True', 'test_a_short_value_that_holds_a_word_of_the_copy_is_another_value'),
    ('a short value with a word read with the copies run into it', "        literal_word = (''.join(pieces[:with_word[0]]), ''.join(pieces[with_word[-1] + 1:])) if with_word else None", "        literal_word = ('', '') if with_word else None", 'test_a_short_quoted_value_matches_when_it_is_what_is_left_of_the_targets_copy'),
    # a3-mask round 3, M-1 (tests/test_masking_words.py): diff compares a copy of the input to the letter
    ('diff reads a copy of the input as shrink does', "    target.exact_echoes = True", "    target.exact_echoes = False", 'test_diff_keeps_the_sign_of_a_held_value'),
    ('diff compares a held value by what is left of it', "    left = (lambda echo, of, **_: echo == of) if exact else remains_of", "    left = remains_of", 'test_diff_compares_a_copy_of_the_input_to_the_letter'),
    ("diff's lines compare a held value by what is left of it", "        if self.exact:\n            return any(norm", "        if False:\n            return any(norm", 'test_diff_compares_a_copy_of_the_input_to_the_letter'),
    # a3-mask round 3, M-2 (tests/test_masking_words.py): a name keeps its number words and its leading / or ../
    ('a name that lost a number word remains of it', "    return INPUT_WORD.findall(part) == INPUT_WORD.findall(whole) and LEAD.match(part)[0] == LEAD.match(whole)[0]", "    return LETTER_WORD.findall(part) == LETTER_WORD.findall(whole) and LEAD.match(part)[0] == LEAD.match(whole)[0]", 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    ('a name that lost its leading slash remains of it', "    return INPUT_WORD.findall(part) == INPUT_WORD.findall(whole) and LEAD.match(part)[0] == LEAD.match(whole)[0]", "    return INPUT_WORD.findall(part) == INPUT_WORD.findall(whole)", 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    ('a name inside a longer copy starts after its slash', "UNIT = re.compile(r'(?<!\\w)[./]*\\w+", "UNIT = re.compile(r'\\w+", 'test_a_quoted_name_that_lost_a_word_names_another_thing'),
    # weak-basis lane (tests/test_weak_basis.py)
    ("make.EXE's driver line read as an error", r"r'^\s*(?:(?:\S*[\\/])?(?:mingw32-)?g?make(?:\.exe)?", r"r'^\s*(?:g?make",
     'test_windows_make_exe_driver_line_is_weak_too'),
    ('weak-basis guard disabled', "    if not target.basis:\n        return ''\n    lost = target.lines.lost([outcome.text for outcome in ended], answer) if target.lines is not None else []", "    if True:\n        return ''\n    lost = target.lines.lost([outcome.text for outcome in ended], answer) if target.lines is not None else []", 'test_a_plain_sentence_error_lost_on_an_empty_answer_is_not_verified'),
    # W2a: what an answer is called, and what the exit code says (whittlelib/refusals.py, shrink.py AnswerFile, cli.py exit_code)
    ('a stop in the check keeps the verified name', '            saved.stopped()\n            raise', '            raise',
     'test_a_stop_during_the_check_leaves_no_file_named_whittled'),
    ('a refusal classed as a file problem', "raise Refused('whittle: GOOD fails the same way too", "raise FileProblem('whittle: GOOD fails the same way too", 'test_good_failing_too_is_refused_with_3'),
    ('a file problem classed as a refusal', "raise FileProblem(f'whittle: {path} is a folder; shrink takes one file", "raise Refused(f'whittle: {path} is a folder; shrink takes one file", 'test_a_folder_where_a_file_is_needed_is_4'),
    ('a sentence of no class ends with 1', "), REFUSED)", "), 1)", 'test_a_sentence_of_no_class_ends_with_3_never_1'),
    ('a verified answer named unverified', "self.path = pathlib.Path(f'{self.stem}.whittled{ext}')", "self.path = pathlib.Path(f'{self.stem}.unverified{ext}')", 'test_a_verified_answer_is_0_and_named_whittled'),
    ('an answer not verified named whittled', "self.unverified = pathlib.Path(f'{self.stem}.unverified{ext}')", "self.unverified = pathlib.Path(f'{self.stem}.whittled{ext}')", 'test_an_answer_that_is_not_verified_is_1_and_named_unverified'),
    ('a checkpoint under the verified name', "write_file(self.initial_unverified, data)", "write_file(self.path, data)", 'test_ctrl_c_puts_the_original_back'),
    # about input items the answer dropped is no lost line and no pin (tests/test_ws.py)
    ('generic last line read as telling', '               and not (names_no_cause(lines[i]) and not detailed(lines, i))]', '               and True]',
     'test_a_task_failed_line_under_makes_error_line_stays_off_the_target'),  # re-pointed 2026-12-21: the form stays weak either way; only which line is the target changes (see the test)
    ('detail under a generic line ignored', 'and not (names_no_cause(lines[i]) and not detailed(lines, i))]', 'and not names_no_cause(lines[i])]', 'test_short_specific_lines_are_not_weak'),
    ('a line that goes on read as generic', "if CAUSE_MARK.search(line) or line.rstrip().endswith(':'):", 'if CAUSE_MARK.search(line):', 'test_short_specific_lines_are_not_weak'),
    ('every short line weak', '        and all(word in FAIL_WORDS or word in GENERIC_WORDS for word in words)', '        and True', 'test_short_specific_lines_are_not_weak'),
    ('bare generic error: is a diagnostic', '(WRAPPER.search(line) or names_no_cause(line))', 'WRAPPER.search(line)', 'test_generic_last_lines_are_weak'),
    ('MSBuild Exec line is the error', 'and not DRIVER_DIAG.search(kind)', 'and True', 'test_a_driver_line_with_the_childs_error_reads_the_childs'),
    ("gradle's task line is the error", "|> Task :\\S+ FAILED\\s*$)'", ")'", 'test_driver_only_outputs_are_weak'),
    ('progress lines refuse right answers', 'if key not in keys and key not in dropped]', 'if key not in keys]', 'test_a_loops_progress_about_dropped_items_is_not_lost'),
    ('any line about items is progress', '    return any(word in PROGRESS_VERBS for word in words) and all(word in PROGRESS_WORDS for word in words)', '    return True', 'test_a_lost_diagnostic_is_lost_still'),
    ('progress let go on an empty answer', 'if not answer or not isinstance(answer, (bytes, str)):', 'if not isinstance(answer, (bytes, str)):', 'test_progress_is_lost_when_the_answer_keeps_the_item_or_is_empty_or_printed_once'),
    ('progress let go though the item stays', 'if all(not all(echo.lower() in held for echo in item) for item in echoes)}', 'if True}', 'test_progress_is_lost_when_the_answer_keeps_the_item_or_is_empty_or_printed_once'),
    ("one item's line taken for a loop's", 'for ck, echoes in items.items() if len(echoes) >= 2}', 'for ck, echoes in items.items() if len(echoes) >= 1}', 'test_progress_is_lost_when_the_answer_keeps_the_item_or_is_empty_or_printed_once'),
    # WS fix round 1 (review of 8ac2ff4..205ae5c): H1, M2, M3
    ('noise above a no-cause line is the target', '    telling = [i for i in telling if i > after]\n', '', 'test_noise_above_a_no_cause_line_is_no_target'),
    ('a located line above a no-cause line is the target', 'LOCATED.match(lines[i]) and i > after]', 'LOCATED.match(lines[i])]', 'test_noise_above_a_no_cause_line_is_no_target'),
    ('a summary line closes nothing', 'and (SUMMARY.search(lines[i]) or not WRAPPER.search(lines[i]))]', 'and not WRAPPER.search(lines[i])]', 'test_noise_above_a_no_cause_line_is_no_target'),
    ("a driver's line closes its child's error", 'and (SUMMARY.search(lines[i]) or not WRAPPER.search(lines[i]))]', ']', 'test_a_driver_line_with_the_childs_error_reads_the_childs'),
    ('progress let go when one item is gone', 'if all(not all(echo.lower() in held for echo in item) for item in echoes)}', 'if any(not all(echo.lower() in held for echo in item) for item in echoes)}', 'test_progress_is_lost_when_the_answer_keeps_the_item_or_is_empty_or_printed_once'),
    ('not found reads as no cause', "'have had was were is are be been with of in during while some all one or and there due to for at'", "'have had was were is are be been with of in during while some all one or and there due to for at not found'", 'test_short_specific_lines_are_not_weak'),
    ('a progress line is the pin', 'return next((line for line in reversed(gone) if line not in self.progressive), None)', 'return gone[-1]', 'test_an_empty_answer_still_refuses_and_pins_no_progress_line'),
    # Class FM (held-out set 3-D; tests/test_fm.py): the first error of the trace that ends the run, Java's main
    # thread, .NET's separator, frame-only lines
    ('the first error read from the output\'s first line that looks like one', 'first_error(ends_run(lines, read, was, self.names, text, at))', 'first_error(lines)', 'test_an_answer_that_drops_the_handled_row_is_accepted'),
    ('a cause printed before the failure left out of the first error', "    start = min([own if own is not None else 0] + [at for at in before if own is None or at < own])", '    start = own if own is not None else 0', 'test_a_threads_error_under_the_programs_own_is_still_a_cause'),
    ("a worker's trace printed after the main thread\'s is the failure", '    if main and main[-1] != errors[-1]:', '    if False:', 'test_javas_main_thread_crash_is_the_failure_wherever_a_workers_trace_is_printed'),
    ('a .NET separator is a statement', '            statement = [l for l in statement[first:] if not STACK_END.match(l)]', '            statement = statement[first:]', 'test_dotnets_separator_is_part_of_the_stack_not_the_message'),
    ('a frame or a separator is the error line', '    written = [i for i, line in enumerate(lines) if line.strip() and not where[i]]', '    written = [i for i, line in enumerate(lines) if line.strip()]', 'test_a_frame_or_a_separator_is_never_the_error_line_nor_the_last_one'),
    ('a frame under the error line taken into it', "    while end < len(lines) and lines[end].strip() and not where[end] \\", "    while end < len(lines) and lines[end].strip() \\", 'test_a_frame_or_a_separator_is_never_the_error_line_nor_the_last_one'),
    # Class FM round 2 (native builder; tests/test_fm.py EndingFailureWithNoStackOfItsOwnTest): the failure that ends
    # the run printed no stack of its own
    ('a value node threw read from the stack above it', 'stack_header_failure(lines, inputs) or node_thrown(lines, inputs)', 'stack_header_failure(lines, inputs)', 'test_the_ending_failure_is_the_target_not_the_handled_trace'),
    ("a stackless main thread crash read from the stack above it", '        if main and own and main[-1] > own[-1]:', '        if False:', 'test_the_ending_failure_is_the_target_not_the_handled_trace'),
    ("another thread's panic read with main's", '    if ending:\n        text = text[ending[0]:ending[1]]', '    if False:\n        text = text[ending[0]:ending[1]]', 'test_a_panic_of_main_ends_the_run_wherever_another_thread_panicked'),
    ("the first error read from before the panic that ended the run", '    if panicked:\n', '    if False:\n', 'test_an_answer_that_drops_the_decoy_is_accepted_by_every_line'),
    ("a failure read as a line has no place to start the first error", "form not in ('exception', 'line')", "form != 'exception'", 'test_an_answer_that_drops_the_decoy_is_accepted_by_every_line'),
    # review 4 LOW-1 (test only): a plant in the shape of the review's P3, the place taken from the logged traceback
    ("the logged traceback is the launcher's place", "        return Failure(said, causes, frames or place, tests, 'exception')", "        planted = extract_frames(text[:text.find('Traceback', text.find('Traceback') + 1)], inputs) if 'ConnectionError' in text else []\n        return Failure(said, causes, planted or frames or place, tests, 'exception')", 'test_launcher_peel_keeps_launcher_cause_over_earlier_logged_exception'),
    ("node's ES-module header not read", r"|node:[\w./-]+):(\d+)\s*$')", r"):(\d+)\s*$')", 'test_a_value_thrown_under_es_modules_ends_the_run'),
    ("node's own line taken as the place", "    own = inputs is not None and not head[1].startswith('node:') and", "    own = inputs is not None and", 'test_a_value_thrown_under_es_modules_ends_the_run'),
    ("main's first panic ends the run", '    n = next((n for n in reversed(main) if not double(n))', '    n = next((n for n in main if not double(n))', 'test_a_panic_main_caught_is_not_the_failure'),
    ("a forced backtrace not read as a panic while panicking", '(n and RUST_BACKTRACE.search(block) and hinted', '(False and RUST_BACKTRACE.search(block) and hinted', 'test_a_panic_main_caught_is_not_the_failure'),
    ("the runtime's words for a double panic not read", '        return bool(DOUBLE_PANIC.search(block) or (', '        return bool(False or (', 'test_a_panic_of_main_ends_the_run_wherever_another_thread_panicked'),
    # q1 data-safety probes (20 Dec): a killed first run's copy, a second whittle on an input in its first run, session files
    ("a killed first run's copy dropped for another's backup", "    if info.get('copy') and not holds(info.get('backup'), info.get('original')):", "    if info.get('copy') and not os.path.lexists(info.get('backup') or ''):", 'test_a_killed_first_run_s_copy_is_never_lost_to_another_whittle_s_backup'),
    ('a second whittle starts during a first run', '        if running_on(path):\n            raise FileProblem(first_run_said(path))', '        if False:\n            raise FileProblem(first_run_said(path))', 'test_a_second_whittle_on_an_input_in_its_first_run_is_refused'),
    ('an unreadable input stops every start', "    except OSError as error:  # held open by another program, or a folder now", "    except FileNotFoundError as error:  # held open by another program, or a folder now", 'test_a_killed_first_run_whose_input_cannot_be_read_never_stops_a_start'),
    ("a session's copy path taken as written", "    if 'copy' in info:\n        own = session[:-len('.json')] + '.original'", "    if False:\n        own = session[:-len('.json')] + '.original'", 'test_a_session_file_naming_files_whittle_did_not_make_touches_none'),
    ("a session's backup path taken as written", "    if 'backup' in info and info['backup'] != info.get('input', '') + BACKUP:", "    if False:", 'test_a_session_file_naming_files_whittle_did_not_make_touches_none'),
    ("another user's session file acted on", "        return os.fstat(f.fileno()).st_uid == os.geteuid()", "        return True", 'test_another_user_s_session_file_is_left_alone', 'posix'),
    # fresh reader of 340d5ef..d437f2d (2026-12-20 night): one per fix
    ('a reader gone early raises', "        if not (isinstance(error, BrokenPipeError) or os.name == 'nt' and error.errno == errno.EINVAL):", "        if True:", 'test_a_reader_that_leaves_early_is_no_traceback'),
    ('threads printing at once: no wait', "        if i < len(lines) and (lines[i].rstrip() == TRACEBACK or THREAD_HOOK.match(lines[i])):", "        if False:", 'test_threads_that_die_together_read_as_one_failure_in_any_print_order'),
    ('mixed frames: next exception not taken', "        elif next_frames(i) or i == ended and next_said(i):", "        elif next_frames(i):", 'test_threads_that_die_together_read_as_one_failure_in_any_print_order'),
    ('empty traceback is a cause', "    chains = [[block for block in chain if block] for chain in chains]", "    chains = chains", 'test_threads_that_die_together_read_as_one_failure_in_any_print_order'),
    ('threads in print order', "    return mask('\\n'.join(chain[0])), chain[0]", "    return 0", 'test_threads_that_die_together_read_as_one_failure_in_any_print_order'),
    ("thread lines printed first not counted", "            announced += bool(THREAD_DIED.match(lines[i]))", "            announced += 0", 'test_threads_that_die_together_read_as_one_failure_in_any_print_order'),
    ('a hang is a full target', "            outcome.basis = 'timeout only'", "            outcome.basis = None", 'test_a_hang_is_a_weak_target_and_an_empty_answer_to_it_is_not_verified'),
    ('an empty hang told as a failure', "        if target == 'timeout':", "        if False:", 'test_a_hang_is_a_weak_target_and_an_empty_answer_to_it_is_not_verified'),
    ('a folder at FILE read at the end', "        except OSError:  # a folder now (the command made one there), or unreadable: the bytes go beside it", "        except KeyError:", 'test_a_command_that_turns_its_input_into_a_folder_never_costs_the_original'),
    ('first-run copy dropped first', "            if self.copy is not None:  # stopped during the first run, or it could not be guarded: nothing guarded", "            if False:", 'test_a_command_that_turns_its_input_into_a_folder_never_costs_the_original'),
    ('own sessions blamed on the command', "            if os.path.normcase(os.path.basename(path)) == own_name and os.path.normcase(os.path.realpath(path)) == own:", "            if False:", 'test_run_inside_the_temp_folder_whittles_own_sessions_are_not_the_commands'),
    # macOS CI on 0d182e8: the temp folder reached through a link (/var is /private/var) read back as its real path
    ('own sessions compared by the path as given', "            if os.path.normcase(os.path.basename(path)) == own_name and os.path.normcase(os.path.realpath(path)) == own:", "            if os.path.normcase(os.path.basename(path)) == own_name and os.path.normcase(os.path.abspath(path)) == own:", 'test_run_inside_a_temp_folder_reached_through_a_link_whittles_own_sessions', 'posix'),
    ('a linked input renamed aside', "        self.path = os.path.realpath(path) if os.path.islink(path) else os.path.abspath(path)", "        self.path = os.path.abspath(path)", 'test_an_input_that_is_a_link_stays_a_link_and_its_file_gets_the_original_back', 'posix'),
    ('weak-basis runs never told apart', "        if not telling:\n            continue", "        if True:\n            continue", 'test_check_tells_apart_errors_printed_over_one_generic_last_line'),
    ('a line one run prints splits the runs', "        telling = {key for key, count in counted.items() if 2 <= count < len(runs)}", "        telling = {key for key, count in counted.items() if 1 <= count < len(runs)}", 'test_check_splits_no_weak_failure_on_a_line_only_one_run_prints'),
    ('a set in another order splits the runs', "                key = canon_sets(key)  # a set printed", "                key = key  # a set printed", 'test_check_splits_no_weak_failure_on_a_set_printed_in_another_order'),
    # review of 10517e4: its one-word merge in check (one_slot) went too wide (ENOSPC / EACCES read as one way) and is
    # gone with its two mutants; a line past the end pins the answer unless the answer says the same number
    ('a line past the end pins the answer', "            or outcome.pointed == PAST_END and outcome.said_line == target.said_line", "            or False", 'test_a_line_the_message_names_that_counts_no_input_does_not_pin_the_answer'),
    ('a line past the end by another number taken', "            or outcome.pointed == PAST_END and outcome.said_line == target.said_line", "            or outcome.pointed == PAST_END", 'test_a_default_line_past_the_answers_end_is_another_place'),
    ('line 0 read as past the end', "    if number is None or number < 1 or not path", "    if number is None or not path", 'test_a_line_a_message_names_is_read_from_the_file_run'),
    ('a file named on another line of the message ignored', "    if any(inputs is None or not inputs.is_input(name) for line in said for name in FILE_NAMED.findall(line)):", "    if any(inputs is None or not inputs.is_input(name) for line in said[-1:] for name in FILE_NAMED.findall(line)):", 'test_a_line_a_message_names_is_read_from_the_file_run'),
    ('only ASCII words on the line pointed at', "WORD = re.compile(r'[^\\W\\d]\\w*')", "WORD = re.compile(r'[A-Za-z_]\\w*')", 'test_a_line_a_message_names_is_read_from_the_file_run'),
    ('the empty last line read as past the end', "        return None if number == count + 1 and (count == 0 or raw.endswith(b'\\n')) else PAST_END", "        return PAST_END", 'test_a_line_a_message_names_is_read_from_the_file_run'),
    ("check keeps every run's output", "        if self.source is not None or (self.keep_text and outcome.basis):", "        if self.source is not None or self.keep_text:", 'test_check_keeps_only_the_output_of_runs_read_on_a_weak_basis'),
    ("the original's runs that point at two lines pin one", "    if len({outcome.pointed for outcome, _ in results}) > 1:", "    if False:", 'test_an_original_whose_runs_point_at_other_lines_pins_no_line'),
    ('the runs before a second search pin a line too', "    if any(o.pointed != target.pointed for o in matching):", "    if False:", 'test_an_original_whose_runs_point_at_other_lines_pins_no_line'),
    ("BAD minus the answer's error that reads as the target's is not told apart", "    return ' (at another line)' if not pointed_alike(target, outcome) else ' (with another whole error)'", "    return ''", 'test_diff_says_what_tells_apart_an_error_that_reads_as_the_target'),
    ('a weak refusal skips the disk check', '        if (self.original and (checked.verified or checked.weak) and not self.in_place', '        if (self.original and checked.verified and not self.in_place', 'test_timeout_target_reading_disk_is_not_verified'),
    ('a passed disk probe still advises reading by name', '            checked.weak = weak_refusal(data, checked.ended, self.target, runner, disk_checked=True)', '            checked.weak = weak_refusal(data, checked.ended, self.target, runner, disk_checked=False)', 'test_timeout_target_in_stdin_mode_includes_stdin_hint'),
    # held-out G11 (tests/test_core.py): cargo test prints failing tests in the order its threads finish
    ('cargo tests read in the order threads finish', '    out.sort(key=lambda test: test[:2])', '    out.sort(key=lambda test: test[0])', 'test_test_runners_name_every_failing_test_and_its_failure'),
    # fix round S67-A: strong-basis check splitting on earlier errors, and strict check keeping copied path tokens
    ('check ignores extra error lines on a strong basis', '        if self.keep_text and self.source is None and not outcome.basis:', '        if False:', 'test_check_tells_apart_different_errors_ending_on_the_same_generic_line'),
    ('strict mask hides copied path tokens as <path>', "    text = PATH.sub('<path>', text) if source is None else PATH.sub(mask_path, text)", "    text = PATH.sub('<path>', text)", 'test_shrink_keeps_unquoted_slash_route_when_shorter_route_hits_same_line'),
    # S67-B: POSIX copies keep permission bits and diff isolates mode changes; a failed check leaves .whittled. at once
    ('diff copies drop file permission bits', '            mode = want_mode(path)\n            if mode is not None:\n                os.chmod(target, mode)', '            mode = want_mode(path)\n            if False and mode is not None:\n                os.chmod(target, mode)', 'test_diff_folder_copies_keep_execute_permission_bits', 'posix'),
    ('a failed check keeps the whittled name', '        if not fits(self.target, ended):\n            self.saved.leave_whittled_name()', '        if False:\n            self.saved.leave_whittled_name()', 'test_a_failed_check_leaves_the_whittled_name_before_searching_again'),
]
# written for the other round-6 build. This build does each job another way, or not at all, so there is nothing
# here for these to break; kept for the day a port brings that code. Each line names what stands in (file:line).
NOT_IN_THIS_BUILD = [
    # `whittle check` has no such rule here: it counts `whittle work folder error (...)` like any other outcome (whittlelib/check.py:15-20); only shrink and diff refuse it, before the search (whittlelib/checking.py:19-26)
    ("check on another's folder: flaky (4e)", "    if checked.foreign:", "    if False:", 'test_a_failure_on_another_whittles_folder_is_never_the_target_nor_flaky'),
    # Lines keys every line as printed, prefix included (whittlelib/fingerprint.py:112, 155); only named() leaves it out of the message (whittlelib/fingerprint.py:393-395)
    ("the JVM's prefix in the line check (2)", "            plain = UNCAUGHT.sub('', ' ' * line[:1].isspace() + ' '.join(line.split()))", "            plain = ' ' * line[:1].isspace() + ' '.join(line.split())", 'test_a_loggers_lines_around_an_error_are_not_the_error'),
    # Lines keeps the first error's keys only (whittlelib/fingerprint.py:186-188, 213); what an <in> stands for is compared in the strict check, whole_alike (whittlelib/fingerprint.py:546-559)
    ("first error's names ignored (3)", "                    if not any(compact(its) == key and (echoes is None or (", "                    if not any(compact(its) == key and (True or (", 'test_the_first_error_keeps_what_it_names_in_every_report_shape'),
    # first_error() takes the lines under the first error up to a blank one, the next error or 4 lines, whatever their indent (whittlelib/fingerprint.py:326-345)
    ("program's next lines named (3)", "            named = not keys or plain[:1] == ' ' or paragraph", "            named = True", 'test_the_first_error_keeps_what_it_names_in_every_report_shape'),
]
if sys.argv[2:]:
    MUTANTS = [m for m in MUTANTS if m[0] in sys.argv[2:]]
    if len(MUTANTS) != len(set(sys.argv[2:])):
        sys.exit(f'mutate: no mutant named {sorted(set(sys.argv[2:]) - {m[0] for m in MUTANTS})}')
# one snapshot at the start, so files edited while the mutants run never reach them (2026-12-18: an edit's temp file
# vanished mid-copy and killed the run); a mutant whose text is not in the code once is STALE, never skipped silently
snapshot = tempfile.mkdtemp()
shutil.copytree(repo, os.path.join(snapshot, 'r'), ignore=shutil.ignore_patterns('.git', '.a3', '*.tmp.*', '__pycache__'))
bad = 0
skipped = 0
for name, old, new, test, *only in MUTANTS:
    if only and only[0] != os.name and not DRY:
        print(f'SKIPPED {name:32} (only {only[0]} can catch it: run it there by name)')
        skipped += 1
        continue
    work = tempfile.mkdtemp()
    shutil.copytree(os.path.join(snapshot, 'r'), os.path.join(work, 'r'))
    # among them, and that is where it is planted (the module is printed with the result)
    sources = [os.path.join(work, 'r', 'whittle.py')] + sorted(glob.glob(os.path.join(work, 'r', 'whittlelib', '*.py')))
    texts = {path: open(path, encoding='utf-8').read() for path in sources}
    where = [path for path in sources if old in texts[path]]
    count = sum(texts[path].count(old) for path in sources)
    if count != 1:
        print(f'STALE!  {name:32} (its text is in the code {count} times, not once)')
        bad += 1
        shutil.rmtree(work, True)
        continue
    path = where[0]
    module = os.path.relpath(path, os.path.join(work, 'r')).replace(os.sep, '/')
    planted = texts[path].replace(old, new)
    try:  # a mutant that does not compile fails every test that runs whittle, so its CAUGHT would prove nothing
        compile(planted, path, 'exec')
    except SyntaxError as error:
        print(f'BROKEN! {name:32} in {module} (the planted code does not compile: {error.msg}, line {error.lineno})')
        bad += 1
        shutil.rmtree(work, True)
        continue
    if DRY:
        print(f'FOUND   {name:32} in {module}')
        shutil.rmtree(work, True)
        continue
    open(path, 'w', encoding='utf-8', newline='\n').write(planted)
    r = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-k', test], cwd=os.path.join(work, 'r'), capture_output=True, text=True)
    ran = [l for l in r.stderr.splitlines() if l.startswith('Ran ')]
    caught = r.returncode and ran and ran[0] != 'Ran 0 tests'  # a filter that matched no test catches nothing
    print(f"{'CAUGHT ' if caught else 'MISSED!'} {name:32} in {module} ({ran[0] if ran else '?'}; {r.stderr.strip().splitlines()[-1]})")
    bad += not caught
    shutil.rmtree(work, True)
shutil.rmtree(snapshot, True)
ran_here = len(MUTANTS) - skipped
print(f'{ran_here - bad} of {ran_here} planted bugs ' + ('located (dry run: nothing ran)' if DRY else 'caught by the tests')
      + (f' ({skipped} more only another OS can catch)' if skipped else ''))
sys.exit(1 if bad else 0)
