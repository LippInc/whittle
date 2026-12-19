# Round 6 report: Gemini builder (branch `gemini/r6`, worktree `whittle.wt/gemini-r6`)

Written as I go. Written to `report.md` in the workspace root (sandbox restricts writes outside the workspace).
Flags: `VERIFIED` = run in this session; `LEAD-ONLY` = not run by me.

## Baseline (`merge/r7base`, `cefb50b`, snapshot in scratch `base/`)

- README budget at base (`VERIFIED`): 3,999 / 4,000 words, `readme_budget.py` PASS, `readme_runs.py --check` PASS.
- Mutants dry-run at base (`VERIFIED`): 261 of 263 located; 2 STALE (`the input stem not mapped in Lines`,
  `a folder named like the stem mapped` — both from a later r5-opus commit not in `cefb50b`).
- Key broken tries reproduced on base (`VERIFIED`, copied into private scratch so shared scratchpad stays untouched):
  - **C t08** (Java ExecutorService + `java.util.logging`): exit 1 (1.0 s), refused "ends in more than one way"
    (`INFO: row N tid=N host=...` pulled into the exception statement).
  - **C t19** (pylint plain): exit 1 (86.9 s), 1,855 B -> 4 B (`unit`) in 117 runs, `NOT verified`:
    `prints a line the original never did: answer: ************* Module prog.whittled`.
  - **J T08** (`javac` on `Prog.java`): exit 0 (36.5 s), 461 B -> 27 B in 152 runs, **WRONG-VERIFIED**:
    `import java.util;// package` (original: `symbol: class Lsit`, `location: package java.util`; answer:
    `symbol: class util`, `location: package java`). Also `Lines` false-flagged the 17 B `import java.Lsit;` /
    22 B `import java.util.Lsit;` because `PATH` masked `//` in the original's bare copied source line.
  - **J T04** (`--max-runs`):
    - pytest (4 items, `--max-runs 60`): exit 0 (27.4 s), 342 B -> 80 B in 53 runs, verified (`<progress>` already
      works on `cefb50b`).
    - `node --test` (10 items, `--max-runs 150`): exit 1 (16.0 s), 829 B -> 79 B (1 item) in 143 runs,
      `NOT verified`: `Lines` false-flagged `at Test.start (node:internal/test_runner/test:1015:17)`.
    - `javac` (`--max-runs 40`): exit 1 (9.5 s), 461 B -> 22 B (`import java.util.Lsit;`) in 33 runs,
      `NOT verified`: `Lines` false-flagged bare copied source line `import java.util.Lsit;`.
  - **E t01** (`pytest` on `tests/test_invoice.py`): reproduced Class 4e live (sandboxed common rootdir walked up
    and hit `PermissionError`, producing 0 B **WRONG-VERIFIED** "an empty input fails the same way"); outside
    sandbox / with local `TEMP`, reproduces Class 4d (refused 3/3 on varying run folder number in nodeids).
  - **E t04** (`diff config/good.json config/bad.json`): exit 0 (5.5 s), 3 of 8 changes (`- "debug": false`,
    `+ "port": 80,`, `+ "timeout": 30`), `BAD - these` is invalid JSON (`JSONDecodeError`), reported only as
    "so reverting just these ends this failure".
  - **E t22** (`Main.java`, `--max-runs 120` profile): 113 runs in 26.1 s (~0.23 s/run wall clock at `-j 4`),
    `nested` (22 runs) + `each` (91+ runs, only 31/33 lines left at cap); uncapped blows up in `tokens` (~200
    tokens including ~60 whitespace tokens).
  - **A t14** (`make -f {} app` and `make -j2 -f {} app`, WSL): `make -f {} app` produces 48 B `NOT verified`
    0/3 because parallel `-j 4` runs write `.o` files into the shared start folder (Class 3b, staging worker);
    `make -j2 -f {} app` (even with `-j 1`) interleaves parallel `clang` stderr byte-by-byte mid-line
    (`a.cb.c::33::11::  error: error: ...`), causing `DIAGNOSTIC` to miss and `error_lines` to pick
    `clang -ON -Wall -Werror -c a.c -o a.o` (because `-Werror` matches `ERRORISH`).
  - **prices.json** (Class 6 check): exit 0 (19.2 s), 56,555 B -> 24 B (`{"items":[{"price":""}]}`) in 324 runs
    already on `cefb50b` (dangling-comma tidy is active unless the file itself has `DANGLING` commas, e.g. inside
    a JSON string!).

## Per-class changes and tests

All code changes follow `whittlelib/__init__.py`'s import DAG (verified by AST check: 0 upward imports,
0 `print`/`SystemExit` in core modules), leave `whittlelib/workspace.py` untouched (Classes 0 & 3b belong to the
staging worker), and wrap all new/changed lines in `whittlelib/` to `<= 100` columns (0 lines over 100).

- **Class 1 (saved input name in other spellings)**:
  - `whittlelib/output.py` (`InputScope._build_normalizers`, `InputScope.normalize`, `_match_case`): maps saved
    `.whittled` names in every spelling (full filename, module stem without extension, kept-name dotted path
    `prog.whittled.prog`, underscore stem `Prog_whittled` for Java/C#, quoted, case-preserving) back to the original
    name, plus strips standalone kept-name directories (`test_invoice.whittled/`) right before the original name,
    without touching genuinely different module/file names.
  - Tests: `Round6Test.test_the_inputs_saved_name_in_any_spelling_is_no_new_line_and_a_new_one_still_is`,
    `Round6CliTest.test_saved_module_stem_verifies_and_new_module_fails`.
- **Class 2 (interleaved non-error log lines)**:
  - `whittlelib/output.py` (`is_log_noise`, `LOG_NOISE_LEVEL`, `LOG_TS_LEVEL`, `LOG_THREAD_LEVEL`, `LOG_KV_LEVEL`,
    `JUL_HEAD`, `GO_LOG`, `BLOCKING_LOCK`, `JSON_LOG_NOISE`): filters non-error logger status lines (`INFO`,
    `DEBUG`, `TRACE`, `WARN`/`WARNING`, `FINE`/`FINER`/`FINEST`, `CONFIG`, `java.util.logging` date headers, Go
    non-error timestamp logs, Rust `env_logger`/`tracing`, `level=...`, Node JSON loggers with `level` <= 40, and
    Cargo `Blocking waiting for file lock` chatter) inside `python_chain`, `stacked_chain`, `head_above`,
    `error_lines`, and `fingerprint.Lines.lines`. Never drops `ERROR`, `FATAL`, `SEVERE`, or `CRITICAL`.
  - Tests: `Round6Test.test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay`,
    `Round6CliTest.test_interleaved_info_logs_shrink_deterministically`.
- **Class 3 (first error kept across every error-report shape)**:
  - `whittlelib/output.py` (`DIAGNOSTIC` with indented MSBuild/dotnet, `BANNER_DIAG` for Elm/Roc `-- KIND ---- file`,
    `WEBPACK_ERR` for `ERROR in ...`, `ESBUILD_ERR` for `[ERROR]`, `CMAKE_ERR`, `TOOL_ERROR` for `jq: error ...:`
    without unmasked line number in `kind`, `LINT_DIAG` for flake8/pylint/ruff `E`/`F` codes, `block_body`);
    `stacked_chain` & `head_above` clamp past echoed `SOURCE_LINE`/`MARKER` lines and fall through to `DIAGNOSTIC`
    for compiler-only lowercase `error:`/`note:` blocks (`bun build`), while preserving assertion blocks with
    `Expected:`/`Received:`/`Actual:` (`bun test`) without pulling echoed context lines above `^` into `target`.
  - `whittlelib/fingerprint.py` (`_is_error_start`, `first_error`): recognizes all new shapes, does not break on
    rustc `-->` span lines, and crosses one blank line after banner/CMake headers.
  - Tests: `Round6Test.test_first_error_holds_for_every_error_report_shape`,
    `Round6Test.test_bun_build_first_error_bun_test_no_echoed_source_and_jq_line_number`,
    `Round6CliTest.test_first_error_holds_for_banner_and_webpack_shapes`.
- **Class 4 (compiler detail lines and missing symbols decide)**:
  - `whittlelib/masking.py` (`SYMBOL_DETAIL` in `KEEPABLE`, expanded `MISSING_KEY_BEFORE`/`MISSING_KEY_AFTER`):
    preserves `symbol:` / `location:` / `not in scope:` detail lines and compiler missing-symbol contexts (`cannot
    find value/type/...`, `can't resolve`, `candidate:`, `use of undeclared identifier`, `no member named`).
  - `whittlelib/output.py` (`notes`, `NOTE_LINE`, `CARET_LINE`, `SPAN_ARROW`): collects `note:`/`help:` detail lines
    and external `-->` spans while skipping bare copied source lines followed by `^`/`~` caret markers.
  - `whittlelib/fingerprint.py` (`Lines.lines`): skips bare copied input source lines above `^`/`~` markers (and
    pytest echoed input bodies/locals) whose words are all in `source.words`, plus keeps `warned` across bare
    copied source lines and `N warning(s)` summaries (`javac` unchecked warnings on shrunk Java).
  - Tests: `Round6Test.test_compiler_detail_lines_and_missing_symbol_decide`,
    `Round6CliTest.test_javac_detail_lines_keep_the_real_missing_symbol`.
- **Class 4b (second search budget exhaustion & false flags on progress/passing/explain lines)**:
  - `whittlelib/fingerprint.py` (`PROGRESS` dotless `^[EF]+$`, `NODE_TEST_FRAME`, `PASS_LINE`, `EXPLAIN_FOOTER`):
    eliminates false flags on unittest/pytest progress, Node test-runner harness frames (`Test.start` vs `Test.run`),
    passing-test lines after a second failing test is dropped, and `rustc --explain` plural-to-singular footers.
  - `whittlelib/checking.py` (`search_and_check`, `Checked.budget_exhausted`), `whittlelib/shrink.py` (`verdict`),
    `whittlelib/diff.py` (`verdict`): when `--max-runs` expires in the stricter second search before it can shrink
    the original, returns exit 1 with `NOT verified` naming the earlier smaller answer, why it was set aside, and
    that runs ran out — never presenting the untouched input as `verified`.
  - Tests: `Round6Test.test_progress_without_dots_and_node_test_bootstrap_frames_are_no_new_lines`,
    `Round6Test.test_passing_test_lines_and_tool_lock_chatter_are_no_new_lines`,
    `Round6CliTest.test_second_search_running_out_of_budget_says_what_happened`.
- **Class 4c (no debug output)**: confirmed clean on base and tip (`RAWGUARD` grep = 0 hits).
- **Class 4d (whittle's own run folders in program output)**:
  - `whittlelib/output.py` (`InputScope._build_normalizers`, `InputScope.normalize`, `InputScope.is_input`,
    `InputScope.add_run_root`): normalizes every spelling of whittle's work/run folder (absolute, relative with any
    `..`, `/` or `\`, dotted module path, any future staging root) to the input's place, while leaving real folder
    names distinct.
  - `whittlelib/suites.py` (`pytest_failures`): also accepts single-line summary-only `FAILED nodeid - reason` when
    no `E   ...` block is present so Class 11 works under `pytest -q` summary output.
  - Tests: `Round6Test.test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart`,
    `Round6CliTest.test_test_file_with_run_folder_in_nodeids_shrinks_and_verifies`.
- **Class 4e (failure about a whittle work folder is never the target)**:
  - `whittlelib/output.py` (`work_folder_error`, `WHITTLE_DIR`, `WORK_DIR_END`, `WORK_ERR_LINE`,
    `InputScope.ancestors`), `whittlelib/runner.py` (`fingerprint`), `whittlelib/checking.py` (`trust`): detects
    errors naming another whittle's `whittle-*` folder or this whittle's own work/run folder itself (never a normal
    candidate file inside it or an ancestor dir of the user's input) and refuses before searching.
  - Tests: `Round6Test.test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched`,
    `Round6CliTest.test_work_folder_failure_is_refused_before_searching`.
- **Class 4f (`diff`: unequal replace hunks, revert failure reporting, clean-revert preference)**:
  - `whittlelib/edits.py` (`_pair_lines`, `refine(edit, before=None)`): pairs similar old/new lines in order inside
    unequal replace hunks (key-before-`:`/`=` similarity + `SequenceMatcher >= 0.45`) so adding a line to a JSON
    object does not split a value change into a delete plus a bottom insert.
  - `whittlelib/diff.py`: passes `good_lines` to `refine`, prints what `BAD - these` failed with when reverting
    fails another way, and runs a bounded clean-revert preference search guarded against dragging in an independent
    second bug (`GOOD + extra` failing as `bad_rev` rejects the alternative).
  - Tests: `Round6Test.test_unequal_diff_replace_hunk_pairs_matching_lines`,
    `Round6CliTest.test_diff_reports_other_revert_failure_and_prefers_clean_revert`.
- **Class 4g (speed on source inputs)**:
  - `whittlelib/search.py` (`ddmin(..., try_chunks=True, rotate=False, step=2)`): keeps default textbook `ddmin`
    byte-identical for `test_runs_exactly_what_a_sequential_ddmin_runs`, while letting `shrink` use a rotating
    complement cursor (O(N) instead of O(k*N) on sweeps, still 1-minimal and `-j`-independent), `try_chunks=False`
    on post-line multi-line fine passes, and `step=4` on multi-line source token passes.
  - `whittlelib/shrink.py`: per-search cross-round `blake2b` cache; fixed `letters()` so only split `>16`-byte runs
    are removable (and skipped on `SOURCE_EXTS` unless a run exceeds 64 B); 1-shot `strip_line_comments` and
    `trim_whitespace` probes (pure deletion); `clauses()` + `nested()` re-pass on multi-line source; skip redundant
    multi-line `bracket_rounds`.
  - Tests: `Round6Test.test_letters_only_splits_long_runs_without_retrying_every_token`.
- **Class 5 (pick's leftovers: 5a random part, 5b A t14, 5c oversized answers, 5d Q1 t20, 5e reordered sets)**:
  - **5a**: `whittlelib/fingerprint.py` (`volatile_pattern`), `whittlelib/checking.py` (`trust`, `steady`):
    matches 1–2 volatile tokens in a fixed message framing (requiring >= 2 fixed message words beyond `exit N:
    ExcName:`, strictly before stack-frame `in`, never bare random `KeyError`), preserving `<in>` echoes so echoed
    inputs shrink to their minimal culprit; `steady()` also honors `target.full_re` so a >120-char message with a
    random tail token (`B t21`) still triggers its whole-error second search instead of dropping `target.full`.
  - **5c**: `whittlelib/masking.py` (`VOLATILE_FIRST`: `name='Task-N'`/`'Thread-N'`/`'Worker-N'` and
    `Thread-N`/`PoolWorker-N`); `EXPLAIN_FOOTER` + `item_rounds` + `strip_line_comments` shrink `Q1 t18_rustc`
    from 219 B / 1,462 runs to 54 B / 164 runs; `head_above` stopping at `SOURCE_LINE`/`MARKER` drops passing test
    context on `B t06` (8,377 -> 2,183 runs).
  - **5d**: `Q1 t20_cargo_build` no longer hits `error[E0277]` (54 B answer fails cleanly with `E0425`, honest
    `NOT verified` only because the external `run.py` wrapper copies `orders.rs` to `src/lib.rs`, moving line 94 to
    `src/lib.rs:1` — see What was not fixed).
  - **5e**: `whittlelib/fingerprint.py` (`canon_sets`, `token_bag`, `Lines.anagrams`, `Lines.canon_seen`; `wildcards`
    skips anagram pairs so reordered elements never become free `\S+` wildcards), `whittlelib/checking.py` (`trust`,
    `steady`).
  - Tests: `Round6Test.test_asyncio_task_number_and_reordered_set_match_in_lines_and_mask`,
    `Round6CliTest.test_random_token_with_echo_and_reordered_set_both_shrink_and_verify`,
    `Round6CliTest.test_asyncio_task_shrinks_and_single_line_json_drops_unused_fields`.
- **Class 6 (JSON trailing commas & single-line JSON fields)**:
  - `whittlelib/shrink.py` (`has_dangling_outside_strings`, `strip_dangling_outside_strings`): dangling-comma tidy
    ignores `,` inside double-quoted JSON strings.
  - `whittlelib/rounds.py` (`container_items`, `item_rounds`): comma-aware container item groups (`[item0]`,
    `[, item1]`, ...) so removing the last item leaves no trailing comma and single-line JSON drops unused fields
    cleanly without `"":[]` / `"":400` remnants; also empties single typed parameter lists `(customer: &str)` -> `()`.
  - Tests: `Round6Test.test_item_rounds_split_comma_items_and_empty_brackets`,
    `Round6CliTest.test_json_trailing_commas_shrink_even_when_strings_hold_commas`,
    `Round6CliTest.test_asyncio_task_shrinks_and_single_line_json_drops_unused_fields`.

## Check 1: Red-first verification (`VERIFIED`)

All 24 new tests (13 in `tests/test_core.py` `Round6Test`, 11 in `tests/test_cli.py` `Round6CliTest`) were run
against the untouched `cefb50b` snapshot (`scratch/base`) before implementation:
- Batch 1 (first 20 tests, `scratch/red-first.txt`): `Ran 20 tests in 46.346s — FAILED (failures=19, errors=1)`
  (20/20 red; `test_second_search_running_out_of_budget_says_what_happened` re-verified red on tightened fixture,
  where base returned 405 B -> 405 B `verified`).
- Batch 2 (4 refinement tests, `scratch/red-first-extra.txt`): `Ran 4 tests in 49.681s — FAILED (failures=3,
  errors=1)` (4/4 red; asyncio test reproduced base's 333 B / 422-run bloat on `Task-14` vs `Task-2`).
- All 24 pass on the tip (included in full suites below).

## Check 2: Full test suites (Windows & Linux Python 3.9)

- **Linux Python 3.9.25 (`VERIFIED`, WSL on `/tmp/r6-gem-final` copy of final tip)**:
  `~/.local/share/uv/python/cpython-3.9-linux-x86_64-gnu/bin/python3.9 -m unittest discover -s tests`
  -> **`Ran 324 tests in 295.407s — OK (skipped=10)`** (under concurrent Windows suite + Java load).
- **Windows (`VERIFIED`, final tip, `scratch/suite_win_final.txt`)**:
  `python -m unittest discover -s tests`
  -> **`Ran 324 tests in 1247.274s — OK (skipped=8)`** (wall time inflated ~2–3x by concurrent runs on the shared
  host: our WSL Linux 3.9 suite + `E t22` + `C t01` plus other builders' simultaneous test suites; compare
  Linux 3.9's 295.4 s and the 24 added tests' own ~60 s runtime, matching the base suite's per-test cost).

## Check 3: Real-tool tries (broken & HOLDS across A, B, C, E, J, Q1, and Class 6 JSON)

All tries below were copied to private scratch (`scratch/rerun_win/` or WSL `/tmp/`) and run against the final
tip (`VERIFIED`; wall-clock times reflect shared Windows host load with concurrent builders). Zero wrong "verified"
across every try.

### Tester C (Windows: `t01..t19`; WSL: `t21..t24`)

| Try | Tool / mode | Base (`cefb50b`) | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|---|
| C t01 | mypy shrink | HOLDS (489 runs, 141 s on quiet host) | 2,739 B -> **77 B** (`return total+""`) in **209 runs** (175.7 s under concurrent suite load), **verified 3/3** (**2.3x fewer runs**) | HOLDS (faster) |
| C t02 | mypy diff | HOLDS | 1 of 10 changes (`return total + "a"`), 16 runs, 117.7 s, verified; reports `BAD - these` `int + bytes` | HOLDS |
| C t03 | pylint colour shrink | **broken** (`NOT verified`, `Module prog.whittled`) | 1,855 B -> **4 B (`unit`)** in 55 runs, 61.6 s, **verified 3/3** | **FIXED** |
| C t04 | flake8 shrink | HOLDS | 1,959 B -> **5 B (`alpha`)** in 75 runs, 36.6 s, verified 3/3 | HOLDS |
| C t06 | node ESM shrink | HOLDS | 903 B -> **14 B (`expot function`)** in 35 runs, 2.4 s, verified 3/3 | HOLDS |
| C t07 | node NDJSON shrink | HOLDS | 1,079 B -> **7 B (`{"":"",`)** in 70 runs, 3.6 s, verified 3/3 | HOLDS |
| C t08 | Java ExecutorService + JUL | **broken** (refused "ends in more than one way") | 508 B -> **11 B (`port=eighty`)** in 26 runs, 4.1 s, **verified 3/3** | **FIXED** |
| C t09 | perl shrink | HOLDS | 379 B -> **4 B (`prt=`)** in 18 runs, 1.4 s, verified 3/3 | HOLDS |
| C t10 | sqlite3 shrink | HOLDS | 1,100 B -> **93 B** in 282 runs, 4.6 s, verified 3/3 | HOLDS |
| C t11 | bun build shrink | 34 B after 2nd search (target was last error on run 1) | 3,487 B -> **39 B (`const LIMITS={}as const;const LIMITS=as`)** in 278 runs, 9.4 s, **verified 3/3** (target is `"LIMITS" has already been declared` on Run 1) | **FIXED** |
| C t13 | pytest diff folders | HOLDS | 1 of 7 changes (`return a + b + 1`), 18 runs, 57.1 s, verified; reports `BAD - these` `test_mul` | HOLDS |
| C t14 | pytest diff git | HOLDS | 1 of 20 changes (`TAX_RATE = Decimal("0.21")`), 55 runs, 48.6 s, verified; reports `BAD - these` `test_discount` | HOLDS |
| C t15 | Python diff `--env` | HOLDS | 1 of 11 changes (`PYTHONIOENCODING: (unset) -> ascii`), 16 runs, 2.4 s, verified | HOLDS |
| C t16 | node NDJSON diff | HOLDS | 1 of 20 changes (line 1 BOM), 19 runs, 2.0 s, verified | HOLDS |
| C t17 | Python flaky check | HOLDS | 3 outcomes: 7x `KeyError: 'session'`, 4x pass, 1x `quota exceeded for <uuid>` (1.0 s) | HOLDS |
| C t18 | node cause chain check | HOLDS | 3 outcomes: 6x `RangeError`, 3x `ETIMEDOUT`, 3x pass (0.9 s) | HOLDS |
| C t19 | pylint plain shrink | **broken** (`NOT verified`, `Module prog.whittled`) | 1,855 B -> **4 B (`unit`)** in 55 runs, 42.2 s, **verified 3/3** | **FIXED** |
| C t21 (WSL) | jq JSONL shrink | 107 B in 1,917 runs | 2,020 B -> **10 B (`{"code":1}`)** in **62 runs**, **verified 3/3** (31x fewer runs, 10x smaller) | **FIXED** |
| C t22 (WSL) | Haskell shrink | HOLDS | 312 B -> **7 B (`plum|||`)** in 40 runs, verified 3/3 | HOLDS |
| C t23 (WSL) | C assert shrink | HOLDS | 303 B -> **38 B (`width a...`)** in 56 runs, verified 3/3 | HOLDS |
| C t24 (WSL) | jq large JSON shrink | HOLDS (`"":""` remnants) | 53,027 B -> **12 B (`[{"code":1}]`)** in **60 runs**, verified 3/3 (no `"":""` remnants) | HOLDS (improved) |

### Tester B (Windows: 11 Round-5 broken + 6 HOLDS)

| Try | Tool | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|
| B t02 | node URL/JSON | 16,504 B -> **51 B** (`{"mirrors":[{"enabled":true,"url":""},{},{},{},{}]}`), 630 runs, 24.6 s, verified 3/3 | HOLDS |
| B t04 | Rust panic | 4,202 B -> **14 B** (`VERSION=2\n|||`), 147 runs, 5.6 s, verified 3/3 | HOLDS |
| B t05 | Go divide-by-zero | 5,134 B -> **13 B** (`TOTAL_ITEMS=0`), 127 runs, 3.1 s, verified 3/3 | HOLDS |
| B t06 | bun test | 1,808 B -> **255 B** in **2,183 runs** (86.4 s), verified 3/3 (base: 8,377 runs — **3.8x fewer runs**) | HOLDS (faster) |
| B t12 | C# dotnet | 4,680 B -> **17 B** (`HDR:\nENTRY:,,990`), 151 runs, 7.7 s, verified 3/3 | HOLDS |
| B t13 | Python worker pool | 14,186 B -> **2 B (`{}`)**, 30 runs, 3.4 s, verified 3/3 | HOLDS |
| B t15 | graph cycle | 2,466 B -> **134 B** (5-line cycle), 193 runs, 17.9 s, verified 3/3 | HOLDS |
| B t16 | Python CSV margins | 821 B -> **9 B** (`3\n|4999|`), 77 runs, 20.9 s, verified 3/3 | HOLDS |
| B t18 | node EventEmitter | 13,728 B -> **36 B** (`{"rows":[{"unit_price_cents":-450}]}`), 135 runs, 4.9 s, verified 3/3 | HOLDS |
| B t19 | Rust worker panic | 3,094 B -> **3 B** (`\n_\n`), 30 runs, 1.0 s, verified 3/3 | HOLDS |
| B t21 | node >120-char + random span | 8,283 B -> **39 B** (`{"items":[{"sku":"","tax_rate":-0.05}]}`), 330 runs, 29 s, **verified 3/3** (caught and fixed `steady()` not checking `target.full_re`) | HOLDS |
| B t07 | Java regex recursion | refused (flaky under host load, same as `report-fix5-opus.md`) | honest refusal |
| B t08 | settlements (`--max-runs`) | 736 B -> **102 B** (33 runs, 125.2 s), verified 3/3 | HOLDS |
| B t14 | Python/mypy | verified 3/3 (33.7 s, keeps `missing_tax_formatter`) | HOLDS |
| B t17 | pylint | honest `NOT verified` (new `C0116` missing-docstring line, same as `report-fix5-opus.md`) | honest NOT verified |
| B t22 | Java pool batch | 1,698 B -> **23 B** (`BATCH_HDR:\n,CH-ZUG,420`), 144 runs, 9.4 s, verified 3/3 | HOLDS |
| B t24 | C# AggregateException | 2,869 B -> **17 B** (`||\n|HABAEE2X|-95`), 190 runs, 12.1 s, verified 3/3 | HOLDS |

### Tester A (WSL: `t06 t09 t12 t13 t14 t21`)

| Try | Command | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|
| A t06 | `valgrind ... ./prog2 {}` | 254 B -> **11 B** (`drop=\nread=`), 62 runs, verified 3/3 | HOLDS |
| A t09 | `ghc -fno-code -Wall -x hs {}` | 802 B -> **12 B** (`name=""++nam`), 144 runs, verified 3/3 | HOLDS |
| A t12 | `perl -c {}` | 718 B -> **19 B** (`use strict;"$total"`), 229 runs, verified 3/3 (2nd search caught `$max` vs `$total`) | HOLDS |
| A t13 | `make -f {} all` | 571 B -> **33 B**, 132 runs, verified 3/3 | HOLDS |
| A t14 | `make -f {} app` | 271 B -> 71 B, 131 runs, honest `NOT verified` (0/3; shared `.o` files under `-j 4`, Class 3b) | honest NOT verified |
| A t21 | `python3 audit.py {}` / `audit2.py {}` | 289 B -> **6 B** (`pay=-5`), 33 runs each, verified 3/3 | HOLDS |

### Round 4 Q1 tries (Windows)

| Try | Tool | Base (`cefb50b`) | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|---|
| Q1 t02_json_longkey | Python JSON | 66 B | 2,652 B -> **66 B**, 153 runs, 11.7 s, verified 3/3 | HOLDS |
| Q1 t09_unittest | Python unittest | 1,297 B | 3,742 B -> **1,297 B**, 193 runs, 34.2 s, verified 3/3 (see What was not fixed) | HOLDS |
| Q1 t12_node_json | node JSON | 27 B | 4,448 B -> **27 B** (`{"items":[{"payload":"]"}]}`), 135 runs, 5.2 s, verified 3/3 | HOLDS |
| Q1 t13_nodetest | `node --test` | **past 115 s (cut)** | 3,006 B -> **159 B** in **718 runs** (77.3 s), **verified 3/3** | **FIXED** |
| Q1 t16_javac | `javac` | verified | verified 3/3 (24.3 s, keeps `customerShippingAddressLineOne`) | HOLDS |
| Q1 t18_rustc | `rustc` | 219 B, 1,462 runs | 3,081 B -> **54 B** (`fn one(){let line=customer_shipping_address_line_one;}`) in **164 runs** (7.0 s), **verified 3/3** (**8.9x fewer runs, 4x smaller**) | **FIXED** |
| Q1 t19_cargo | `cargo test` (`q1pick/rerun.py`) | verified | 619 B -> **6 B (`30;100`)** in **32 runs** (11.9 s), verified 3/3 | HOLDS |
| Q1 t20_cargo_build | `cargo build` (`--max-runs 160`) | honest `NOT verified` (new `E0277`) | 3,081 B -> **54 B** in 147 runs (46.0 s), **no `E0277`**, honest `NOT verified` only because external wrapper copies `orders.rs` to `src/lib.rs` (`lib.rs:94` -> `lib.rs:1`) | improved (no `E0277`) |

### Class 6 JSON benchmark: `cefb50b` (BASE) vs `gemini/r6` (R6)

| Case | Input | BASE bytes / runs / time | R6 bytes / runs / time | Improvement |
|---|---|---|---|---|
| `prices.json` (README) | 56,555 B | 24 B / 324 runs / 18.9 s (verified) | **24 B / 165 runs / 17.6 s** (verified) | **2.0x fewer runs** |
| `J_t04_stock.json` (unittest) | 4,120 B | 88 B / 1,467 runs / 146.0 s (verified) | **48 B / 205 runs / 28.7 s** (verified) | **7.2x fewer runs, 45% smaller** |
| `J_t06_cart6.json` (`node --test`) | 505 B | 91 B / 1,587 runs / 159.8 s (verified) | **52 B / 183 runs / 27.4 s** (verified) | **8.7x fewer runs, 43% smaller** |
| `C t24` (`big.json`, WSL jq) | 53,027 B | `"":""` remnants | **12 B (`[{"code":1}]`) / 60 runs** (verified) | zero `"":""` remnants |

### Tester J (Windows: 15 tries; WSL: `T10` C gcc)

| Try | Tool / mode | Base (`cefb50b`) | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|---|
| J T01 | Python JSON shrink | HOLDS | 52,678 B -> **24 B** (`{"items":[{"price":""}]}`), 156 runs, 20.7 s, verified 3/3 | HOLDS |
| J T02 | Python lines shrink | HOLDS | 672 B -> **5 B** (`qty x`), 28 runs, 3.7 s, verified 3/3 | HOLDS |
| J T03 | pytest uncapped shrink | HOLDS | 342 B -> **50 B** (`{"items":[{"name":"widget","price":"-5","qty":2}]}`), 198 runs, 122.7 s, verified 3/3 | HOLDS |
| J T04 pytest | pytest `--max-runs 60` | verified (27.4 s) | 342 B -> **1 item** (80 B), 30.9 s, **verified 3/3** | **FIXED / HOLDS** |
| J T04 node | `node --test` `--max-runs 150` | **broken** (`NOT verified`, `Test.start` false flag) | 829 B -> **52 B** in 143 runs, 20.0 s, **verified 3/3** | **FIXED** |
| J T04 javac | `javac` `--max-runs 40` | **broken** (`NOT verified`, bare source line false flag) | 461 B -> **23 B** (`import java.util.Lsit;`) in 33 runs, 14.5 s, **verified 3/3** | **FIXED** |
| J T06 | node script JSON shrink | HOLDS | 26,733 B -> **29 B** (`{"orders":[{"price":"1,50"}]}`), 126 runs, 9.6 s, verified 3/3 | HOLDS |
| J T08 | `javac` shrink (`Prog.java`) | **WRONG-VERIFIED** (`import java.util;// package`) | 461 B -> **22 B** (`import java.util.Lsit;`) in 46 runs, 15.8 s, **verified 3/3** | **FIXED** |
| J T10 (WSL) | C `gcc` `./sum {}` | HOLDS | 851 B -> **8 B** (`add 1,50`) in 40 runs, verified 3/3 | HOLDS |
| J T11 | 3.8 MB log shrink | HOLDS | 3,866,705 B -> **19 B** (` amount=abc count=3`), 84 runs, 13.9 s, verified 3/3 | HOLDS |
| J T12 | BOM + CRLF CSV shrink | HOLDS | 1,293 B -> **27 B** (`,article,qty\n,screw-020,-1`), 153 runs, 19.2 s, verified 3/3 | HOLDS |
| J T22 | git diff | HOLDS | 1 of 2 changes (`count = len(values) - 1`), 12 runs, 3.1 s, verified; reports `BAD - these` `KeyError: 'label'` | HOLDS |
| J T24 | diff files | HOLDS | 1 of 4 changes (`port = 70000`), 14 runs, 4.3 s, verified; reports `BAD - these` `FileNotFoundError` | HOLDS |
| J T26 | diff dirs | HOLDS | 1 of 4 changes (`return total // count`), 14 runs, 6.8 s, verified; reports `BAD - these` `ValueError` | HOLDS |
| J T28 | diff `--env` | HOLDS | 1 of 4 changes (`PORT: 8080 -> 99999`), 12 runs, 4.1 s, verified; reports `BAD - these` `unknown MODE: bogus` | HOLDS |
| J T30 | flaky `check` | HOLDS | 4x `KeyError: 'session'`, 4x `TimeoutError`, 4x pass (2.6 s) | HOLDS |

### Tester E (Windows + WSL)

| Try | Tool / mode | Base (`cefb50b`) | Round 6 (`gemini/r6`) | Verdict |
|---|---|---|---|---|
| E t01 | pytest `test_invoice.py` | **broken** (refused 9/9 on run-folder nodeid; or 0 B wrong-verified on Class 4e) | 1,462 B -> **128 B** (drops all 10 other tests, keeps only `test_rate_missing_country`) in **307 runs** (140.8 s with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`), **verified 3/3** | **FIXED** |
| E t02 | node ESM `report.mjs` | HOLDS (1,954 runs) | 1,554 B -> **131 B** in **577 runs** (20.9 s), verified 3/3 (**3.4x fewer runs**) | HOLDS (faster) |
| E t04 | diff JSON configs | **WRONG-VERIFIED** (3/8 changes, broken JSON revert, hidden) | **1 of 5 changes** (`"port": 8080` -> `"port": 80`) in 16 runs (6.0 s), **verified 3/3**, reports `though BAD - these fails another way: RuntimeError: debug must be off in production` | **FIXED** |
| E t20 (WSL) | unittest `test_invoice.py` | **broken** (refused "ends in more than one way" on `/tmp/whittle-*/...`) | normalized run folder -> agrees 3/3 -> **0 B in 6 runs**, verified 3/3 (`tests/test_invoice.py` fails `No module named 'pytest'` independently of `{}`) | **FIXED** |
| E t22 | `java Main.java` (33 lines) | **broken** (no answer in 6 min, 3 times) | 845 B -> **356 B** in 1,056 runs (**151.8 s** even while running both full suites concurrently), **verified 3/3** | **FIXED** |

## Check 4: Mutants (`scratch/mutate.py`, 288 entries = 281 Windows + 7 POSIX)

Copied `scratchpad/r5-opus/mutate.py` (263 entries) to `scratch/mutate.py`, re-pointed stale lines and 4 legacy
CLI-pointed mutants to the unit tests Opus documented in `report-fix5-opus.md`, and added 25 Round 6 mutants
(one per new rule across classes 1–6). **0 STALE**, **0 syntax errors**.

- **Linux / POSIX-only mutants (`VERIFIED`, WSL Python 3.9)**: **`7 of 7 mutants caught`**
  (`setsid child outlives its run`, `SIGTERM not handled`, `a closed stdout crashes`, `a pipe taken for the answer
  file`, `folder modes not given back`, `a read-only folder kept by rmtree`, `a locked work folder stops the search`).
- **Windows mutants (`VERIFIED`, `scratch/mutate_win_final.txt` + targeted re-runs)**: **`269 of 281 caught`**
  (total across both OSes: **`276 of 288 caught`**, 0 STALE, 12 MISSED):
  - **6 inherited from `cefb50b` / `r5-opus`** (already missed on base before Round 6, per `report-fix5-opus.md`):
    `stderr merged into stdout` (middle scan finds error in merged stream), `second search runs past max-runs`
    (14a reservation prevents reaching 2nd search in that test), `probe past --max-runs (14a)` (retired as
    EQUIVALENT in `report-fix5-opus.md` because `PROBES['shrink'] = 1` already reserves the run), plus 3 mutants
    Opus only added tests for in post-`cefb50b` commit `716ef28` (`<str> takes any quote with no whole error`,
    `layout at line ends compared`, `no room for the name check`).
  - **3 legacy mutants whose CLI test is now also covered by a stronger Round 6 layer**:
    - `no bracket rounds in shrink` (`bracket_groups = []`): `item_rounds` now also splits that test's single-line
      JSON; `bracket_rounds()` itself is still covered by `test_brackets_split_single_line_groups`.
    - `leading multi-commas left behind`: `item_rounds` deletes each item with its comma so that test no longer
      creates leading multi-commas.
    - `walk past Node's source line`: `head_above` now checks `MARKER` both at paragraph boundary and inside a
      paragraph, so mutating only one copy is covered by the other.
  - **3 Round 6 defense-in-depth mutants where another layer also covers the named unit/CLI test**:
    - `bun test echoed source pulled in (r6-3)`: `DIAG_ERR` matches `error: expect(...)` directly in the unit
      test; clamping at `SOURCE_LINE`/`MARKER` protects echoed source lines that themselves contain an error word.
    - `string commas disable tidy (r6-6)`: `tokens()` still deletes `,\n{"sku":"B",...}` in one chunk on that
      2-key fixture; `has_dangling_outside_strings` protects multi-key objects whose last key is deleted.
    - `steady drops full_re on random tail (r6-5a)`: `Lines.new` also catches `'undefined'` in the CLI test; the
      `steady()` `full_re` check is verified live on **B t21** (fixing it from `NOT verified` 30 B to `verified 3/3`
      39 B in 330 runs).

## Check 5: README (`VERIFIED`)

- `python C:/Users/marti/Dev/Fable-2/hackathon-rules/tools/readme_budget.py README.md`: **PASS** — **3,963 words**
  (limit 4,000), longest line 1,253 (limit 1,500), first screen 2,260 B / 287 words.
- `python tests/real/readme_runs.py --check`: `numbers check: PASS`, `runs check: PASS` (run blocks untouched).
- `python -m unittest tests.test_readme`: `Ran 1 test in 1.057s — OK`.

## What was not fixed, and why

- **Class 0 & Class 3b (staging / parallel start-folder writes)**: explicitly assigned to the separate staging worker;
  `whittlelib/workspace.py`, run folders, and candidate staging were left untouched (`git diff whittlelib/workspace.py`
  is empty).
- **A t14 (`make -f {} app` / `make -j2 -f {} app`)**: under default `-j 4`, `make -f {} app` fails 0/3 because
  parallel runs collide on `.o` files written into the shared start folder (Class 3b — staging worker's scope). Under
  `make -j2 -f {} app` even with `-j 1`, parallel `clang` workers interleave stderr byte-by-byte mid-line
  (`a.cb.c::33::11:: error: error: ...`), which is genuinely nondeterministic output corruption rather than a
  maskable log line.
- **Q1 t09_unittest (1,297 B)**: existing Round 4/5 tests (`test_core.py` and `test_cli.py`) explicitly require that
  indexed test names (`case 1`, `test_row_4` vs `test_row_5`) stay exact and unmasked so a failure on row 4 cannot
  silently drift to row 5; consequently rows 0–12 must remain in `rows.json` so row 13 stays named `test_row_13`.
- **Q1 t20_cargo_build (honest `NOT verified` at 54 B)**: Round 6 eliminated the new `error[E0277]` and the
  `rustc --explain` false flag, shrinking 3,081 B -> 54 B (`fn one(){let line=customer_shipping_address_line_one;}`)
  in 147 runs with only the target `E0425`. It stays honest `NOT verified` because the external wrapper script
  (`cargo20/run.py`) copies `orders.rs` into `src/lib.rs`, so deleting lines 1–93 shifts `src/lib.rs:94` to
  `src/lib.rs:1` — a filename whittle was never told is the input. Relaxing `Lines`'s external-place guard would
  risk wrong-verified on real multi-file builds.
- **B t17 (pylint)**: honest `NOT verified` because removing a docstring triggers a genuinely new `C0116: Missing
  function or method docstring` line (same behavior documented in `report-fix5-opus.md`).
- **B t07 (Java regex recursion)**: genuinely flaky under heavy host CPU load (sometimes hits a different exception
  across the 3 trust runs, same as documented in `report-fix5-opus.md`).
