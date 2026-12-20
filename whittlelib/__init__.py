"""whittle's code, one module per job; whittle.py at the top of the repository is the command that runs it.

Each mode turns its input into units and knows how to build a candidate from some of them; running, fingerprinting,
searching and checking are shared. The modules, from the bottom up (each imports only those above it):

    text         two small helpers for lines of text: cut, indent
    refusals     how whittle stops with one sentence and no answer: Usage, Refused, FileProblem (exit 2, 3, 4)
    masking      blanks out what changes from run to run in a message (ids, paths, numbers, quoted values)
    scope        which paths belong to the changing input, path/saved-name normalization, and work-folder checks
    traces       stack frames, exception chains, aggregates, Valgrind/sanitizer crash readers, and log-noise filter
    errors       chooses what one run's output says went wrong: launcher peel, stack headers, diagnostics, error lines
    suites       reads a test runner's report (pytest, jest, go test, ...) into one failure per failing test
    fingerprint  names a failure from those: the signature the search compares, the strict one the check compares
    processes    starts and ends whole process trees: Windows Job Objects, Linux's subreaper, POSIX groups
    files        deletes, writes and tests files and folders where Windows and POSIX differ
    places       where the input lives: the start folder watched, candidates beside the input or in
                 its place, all put back at the end or at the next start after a kill
    workspace    the run folders: each run sees its candidate's files and nothing an earlier run left
    runner       runs the user's command and fingerprints each run; the progress line; --match's helper
    rounds       how the units are grouped from coarse to fine: indentation blocks, brackets, single units
    search       delta debugging (ddmin) and the rounds around it
    checking     trusts the failure before the search, checks the answer after it, searches again if needed
    inputs       reads GOOD and BAD: files, folders, git revisions, environment dumps
    edits        turns two trees into edits, builds a candidate from some of them, shows an answer as a diff
    shrink, diff, check
                 the three modes
    cli          the command line: options, the mode, signals, the exit code
"""
