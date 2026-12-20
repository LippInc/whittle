"""How whittle stops with one sentence and no answer. Each way is a SystemExit carrying that sentence, as argparse's
own errors are (no `except Exception` between takes it for a bug in whittle), and cli.main ends with the code of its
class:

    Usage        2   an option that proves bad only once whittle runs
    Refused      3   because of what the command does, whittle will not search
    FileProblem  4   a file or folder whittle cannot use

A SystemExit with a sentence and none of these classes ends with 3 as well (cli.main), never with 1. The other codes
are not raised: 0 and 1 are what a mode returns for an answer, verified or not, 70 is cli.InternalError, and 128 + N
is a signal's. The README's table "Exit codes" says each in a line; tests/test_exit_codes.py runs whittle once per
line."""


class Usage(SystemExit):
    """An option whittle can refuse only once it runs (a --match pattern that backtracks without end): the code
    argparse gives a bad option, 2. A number or pattern that is bad on its face is argparse's own error."""


class Refused(SystemExit):
    """whittle will not search for this failure, because of what the command does: it passes, it ends in more than one
    way, GOOD fails as BAD does, --match is never found, or the failure is whittle's own (it names a work folder).
    Exit 3: no answer was made, unlike exit 1, an answer that is not verified."""


class FileProblem(SystemExit):
    """A file or folder whittle cannot use: missing, unreadable, not a regular file, a folder where a file is needed, a
    revision git cannot read, a program that will not start, or a file in the way of the answer or of whittle's
    candidates. Exit 4."""


# (the class, the code cli.main ends with), most specific first
CODES = ((Usage, 2), (Refused, 3), (FileProblem, 4))
REFUSED = 3  # also the code of a SystemExit with a sentence and no class here
FILE_PROBLEM = 4
