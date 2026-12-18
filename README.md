# whittle

**Find the smallest thing that still breaks it.** Give whittle something that fails, plus the command that shows
the failure. It hands back the smallest piece that still fails *the same way*, and checks the answer before it says
so (a diff's answer both ways: GOOD plus it fails, BAD minus it does not).

**Discipline: Sprint.** One file, [`whittle.py`](whittle.py), Python 3.9+ standard library only, nothing to install.

A real regression, pytest [#15412](https://github.com/pytest-dev/pytest/issues/15412): `pytest.approx` started
raising `TypeError` for a list holding `None`. `git bisect` stops at a commit that adds 159 lines and removes 49 in 2
files. Given that commit and the upstream regression test, whittle names the lines that cause it:

<!-- run pytest -->
```
```
<!-- end pytest -->

| You have | whittle tells you |
|---|---|
| a big input that crashes a program | the few bytes that still crash it the same way (`shrink`) |
| a good and a bad config, or environment | which change breaks it (`diff`, `diff --env`) |
| a good and a bad version of the code | which changed lines break the tests (`diff` on folders or git revisions) |
| a failure you don't trust | whether it is stable, and every way it ends (`check`) |

The honest limit: whittle needs a command that shows the failure, and runs it many times. A test that takes ten
seconds makes a slow answer.

## Try it in five minutes

```
git clone https://github.com/LippInc/whittle && cd whittle     # Python 3.9+, nothing else
python3 -m unittest discover -s tests                            # the test suite
```

A price list with one bad price in it (`"1,50"`), and a script that totals it. whittle shrinks the file to the
smallest price list that still crashes the script in the same place:

<!-- run prices -->
```
```
<!-- end prices -->

A test that fails only sometimes. `check` runs it and lists every way it ended, so you know before you debug:

<!-- run check -->
```
$ python3 whittle.py check --runs 12 -- python3 tests/fixtures/flaky.test.py counter.txt
    4x  exit 1: TimeoutError: upstream slow in <module>  (0.17-0.24 s)
    4x  pass  (0.05-0.12 s)
    4x  exit 1: KeyError: <str> in <module>  (0.14-0.20 s)
[0.4 s, exit 1]
```
<!-- end check -->

## Three real failures

**A regression in pytest** (above). The full run, `python3 tests/real/run_15412.test.py`, clones pytest, runs
`git bisect` and then whittle three times: on the whole pull request, on the commit bisect named, and on that commit
with the check you would write for a shrinker, a grep for the error message (`--match`). The grep ends at the message
string alone: inserted by itself that line is an `IndentationError`, and Python's traceback prints it, message and
all. The words match; the failure is another one. Its output is in [docs/runs/pytest.txt](docs/runs/pytest.txt).

**A crash in Python's email package**, in a nightly script that reads a mailing-list archive. The archive is
synthetic (made-up people), with two real CPython bugs planted in it
([gh-159621](https://github.com/python/cpython/issues/159621),
[gh-151857](https://github.com/python/cpython/issues/151857)). By default whittle keeps the first one. With
`--any-failure` (any crash will do, the simplest check there is), it drifts to an empty file, which crashes the
script's own statistics instead:

<!-- run mailbox -->
```
```
<!-- end mailbox -->

**A test that passes in the terminal and fails in a git hook.** It makes its own throwaway repository, as many test
suites do. Inside a pre-commit hook git exports variables to it, and one of them points its `git add` at the outer
commit's index. whittle runs inside the hook and compares the two environments:

<!-- run hook -->
```
```
<!-- end hook -->

## Next to the tools you know

- **git bisect** names a commit. whittle names the lines inside it, and diffs files, folders and environments too.
- **Shrink Ray** and **picire** shrink one input, given a script you write that exits 0 while the input is still
  "interesting" (Shrink Ray needs Python 3.12+, picire 3.10+, both from pip). whittle runs the failing command as it
  is and works out "the same failure" itself, also isolates what changed between a good and a bad version, and is
  one file that runs on Python 3.9.

## How it works

whittle is one algorithm, delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing
Input", 2002), with a thin layer per mode.

1. **Trust the failure first.** The failing case runs `--runs` times (default 3). If it passes, or ends in more than
   one way, whittle stops and says so instead of chasing noise. The slowest of these runs sets the timeout for the
   rest (three times as long, plus a second).
2. **Name the failure.** A run's fingerprint is how it ended (exit code, signal or timeout) plus what survives any
   change to the input: the exception, its message, the innermost function, the names of failed tests. Paths,
   numbers, quoted values, addresses and times are masked. A candidate counts only if it fails with the *same*
   fingerprint.
3. **Search.** The units (blocks, lines, tokens, changes, variables) are split into chunks; each chunk is tried
   alone, then everything but each chunk. The first candidate that still fails the same way becomes the new set;
   when none does, the chunks get smaller. It stops when no single unit can be removed: the answer is 1-minimal.
4. **Check the answer both ways.** For a diff, GOOD plus the answer must fail as the target, and BAD minus the
   answer must not. If BAD minus the answer still fails, whittle says that other changes cause it too.

Every smaller failing case is saved the moment it is found, so Ctrl-C or `--max-runs` still leaves the best answer
so far. A round's candidates run in parallel (`-j`), each in its own folder, but the winner is always the first in
list order, so the answer is the same with `-j 1` and `-j 8` (a test checks that).

| Mode | Units, coarse to fine | A candidate is |
|---|---|---|
| `shrink FILE` | indentation blocks (shallow to deep), lines, tokens | the file with some units removed |
| `diff GOOD BAD` (files, folders, git revisions) | files, hunks, indentation blocks, lines | GOOD plus some of the changes |
| `diff --env` | variables | GOOD's environment plus some of BAD's values |
| `check` | none | the same command, `--runs` times |

## Decisions

- **One search for every mode.** Each mode only says what its units are and how to build a candidate from some of
  them, so a fix to the search fixes every mode, and five kinds of input fit in one small file.
- **Same failure, not the same words.** A shrinker's check is usually a grep for the error message, and on pytest
  that drifts to a syntax error that prints the message (above). Any non-zero exit drifts further, to the easiest
  bug in the file (the mailbox). whittle compares fingerprints, so another failure never passes for the real one.
  On pytest the exception type alone was not enough either: pytest prints no function names, and a `TypeError` from
  a broken constructor looked like the real one. The message is part of the fingerprint since then.
- **Blocks before lines.** A block is a line, everything indented under it, and its closing bracket, so a whole JSON
  object or function goes in one step and the input stays well-formed. No parser: it works on JSON, Python, YAML, C
  or logs alike. Diffs use the same blocks, so an added `if` and its body can go together.
- **A dangling comma is tidied away.** Removing the last item of a list leaves a comma before the closing bracket,
  which most formats reject. When the original file has no such comma anywhere, candidates get theirs removed; a
  file that already has them (Python tuples, CSV) is left exactly as written.
- **No byte round.** Bytes after tokens removed nothing on the price list and cost runs, so it was cut.
- **Renames are paired** (git's rule: a deleted and an added file at least 50 % alike), so the culprit lines in a
  renamed file are found as lines, not as "the whole new file".
- **The answer never overwrites a file of yours.** It goes to `FILE.whittled.EXT`, not `FILE.min.EXT`, which is
  often a real minified file next to the input.
- **No shell.** The words after `--` run as given; `{}` becomes the candidate's path wherever it appears, inside a
  word too (as in `find -exec`); with no `{}` the candidate is fed on stdin. A git revision is read with
  `git archive`, so your checkout is never touched.

## Bad input

Every one of these ends in one sentence (or the usage), never a traceback:

<!-- run bad -->
```
$ python3 whittle.py shrink missing.json -- python3 tests/fixtures/price.test.py {}
whittle: No such file or directory: missing.json
[0.1 s, exit 1]
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 -c pass
whittle: tests/fixtures/prices.json passes in all 3 runs, so there is nothing to find
[0.2 s, exit 1]
$ python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/flaky.test.py counter.txt
whittle: tests/fixtures/prices.json ends in more than one way: exit 1: KeyError: <str> in <module> | exit 1: TimeoutError: upstream slow in <module> | pass
see `whittle check` for how often each happens, or use --match or --any-failure
[0.2 s, exit 1]
$ python3 whittle.py diff tests/fixtures/prices.json tests/fixtures/prices.json -- python3 tests/fixtures/price.test.py {}
target: exit 1: ValueError: could not convert string to float: <str> in parse_price  (BAD fails this way 3/3; GOOD: exit 1: ValueError: could not convert string to float: <str> in parse_price)
whittle: GOOD fails the same way too, so the difference is not what causes it
[0.3 s, exit 1]
$ python3 whittle.py diff v0.1 v0.2 -- python3 tests/fixtures/price.test.py {}
whittle: v0.1 is not a file, a directory or a git revision of the repository here
[0.1 s, exit 1]
$ python3 whittle.py check -- no-such-program
whittle: The system cannot find the file specified: no-such-program
[0.1 s, exit 1]
$ python3 whittle.py shrink tests/fixtures/prices.json
usage: whittle [-h] [--runs RUNS] [--timeout TIMEOUT] [-j JOBS]
               [--match MATCH] [--any-failure] [--max-runs MAX_RUNS] [--env]
               {shrink,diff,check} [inputs ...]
whittle: error: put the command to run after `--`, e.g. whittle shrink crash.json -- python3 parse.py {}
[0.1 s, exit 2]
```
<!-- end bad -->

## Limits

- It needs a command that shows the failure, and runs it many times: a slow test makes a slow answer.
- A flaky failure is detected (`check`, and the trust step), not fixed. `--match` pins one outcome.
- 1-minimal is not minimal: when two changes can only be removed together (a rename and the import that follows
  it), both stay in the answer.
- Tree diffs edit text files line by line; binary files change only as a whole. A path that is a file on one side
  and a folder on the other is not supported.
- Every file a run changed (its modification time moved) is written again before the next run, so a run that edits
  its own files cannot change the next one; files a run *creates* do stay for the next run in the same folder.
- `shrink` copies the file alone into a temp folder. A file that needs its neighbours (a script importing a module
  next to it) fails differently there; the `target:` line shows that before the search starts.
- A git revision is read as the folder you run whittle from: run it from the top of the repository to diff the
  whole tree.
- An input that will not shrink at all (a long minified line, a file with a checksum) costs about four runs per
  token in the last round, and the search's memory grows with it.
- Environment dumps are one `KEY=VALUE` per line; a value that spans lines is not supported.
- `{}` is replaced inside every word after `--`, so a `python3 -c` script that has a `{}` of its own (an empty dict)
  breaks; put such a script in a file.

## How AI tools were used

TODO before submission: written by the team at the code walk-through (rule R7).

## Tests and line count

The suite runs with the standard library only. The real-world scripts in `tests/real/` need git and network.
The files in `tests/fixtures/` are the small broken programs the examples run against, not tests. They are named
`*.test.py` because the line counter, on Windows, does not see the `tests/` folder (it splits git's `/` paths on
`\`); the name keeps them out of the count there too.
Every output in this README is regenerated from the current code by `python3 tests/real/readme_runs.test.py`, which
also fails if a number in the text was not printed by one of those runs.

<!-- run tests -->
```
```
<!-- end tests -->

<!-- run lines -->
```
```
<!-- end lines -->
