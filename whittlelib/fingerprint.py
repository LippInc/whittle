"""Fingerprints: the name of a failure that survives changes to the input. The signature is what the search
compares; the strict fingerprint, the whole error, is what the final check compares too, so an answer that fails
with another message is not called verified."""
import functools
import re

from .text import cut
from .masking import MISSING_KEY_ERROR, QUOTED, Source, Whole, has_missing_key, mask
from .output import COLOUR, NAMED, Failure, single_failure
from .suites import test_failures


class Outcome(str):
    """How a run ended, as the search compares runs: `pass`, `timeout`, `output matches`, or a failure's signature
    (`exit 1: KeyError: 'price' in total`). Once shrink or diff has given the runner its input, a failure also has:
    `full`, its strict fingerprint, a Whole, which the final check compares too (None when there is none to compare);
    `printed`, the error as printed, cut to 300 characters, for a person to read. `basis`: when whittle read no
    specific error message, what it compared instead (`exit code only`, `exit code and last line only`, ...)."""
    full = None
    printed = None
    basis = None


def failure(text, inputs=None):
    """What a run's output says went wrong, as raw lines: a Failure (said, causes, frames, tests, form).

    When the output comes from a test runner with per-test failure blocks (`unittest`, `pytest`, `node --test`,
    `cargo test`, `jest`, `vitest`, `mocha`, `go test`, `rspec`, JUnit/Maven/Gradle, `dotnet test`, `PHPUnit`),
    `form` is `'tests'` and `said` is a sorted list of `(test_name, sub_failure)` pairs — every failing test and its
    own failure count. Otherwise `single_failure()` reads the exception (with its message, cause and innermost frame;
    frames outside `inputs` keep their line number), else a compiler's first error (coded or plain `error:`), else
    the line that looks most like an error (`'line'`), or a weak fallback (`'code'`, `'summary'`, `'last'`).
    """
    text = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    tests = test_failures(lines)
    if tests:
        each_test = [(name, single_failure('\n'.join(body), inputs) if any(line.strip() for line in body) else None)
                     for name, body in tests]
        each_test.sort(key=lambda item: (item[0], render(item[1]) if item[1] else ''))
        return Failure(each_test, [], [], [], 'tests')
    return single_failure(text, inputs)


def named(statement):
    """A statement's exception name and its whole message: [`pkg.Err [E1]: a`, `  b`] -> ('Err [E1]', 'a b'). With no
    `Name: ` in its first line (a bare `KeyError`, Ruby's `x.rb:3:in 'f': msg (Err)`) the name is None."""
    first = NAMED.search(statement[0])
    rest = statement[0][first.end():] if first else statement[0]
    return first and (first[1] or first[2]), ' '.join(line.strip() for line in [rest] + statement[1:] if line.strip())


def diagnostic(said):
    """A compiler diagnostic's kind, as printed (`error[E0308]`, `fatal error`), and the rest it says, on one line."""
    kind, _, message = said[0].partition(': ')
    return kind, ' '.join([message] + [line.strip() for line in said[1:]])


def summary(statement):
    """One statement as the signature shows it: the name, and the message masked and cut to 120 characters (missing
    keys keep their full key up to 2,000 characters)."""
    name, message = named(statement)
    is_key = bool(name and MISSING_KEY_ERROR.search(name))
    masked = mask(message, key_error=is_key)
    limit = 2000 if is_key or (len(masked) > 120 and has_missing_key(message, is_key)) else 120
    message = cut(masked, limit)
    return f'{name}: {message}' if name and message else name or message


def signature(text, inputs=None):
    """Name a failure by what survives any change to the input: the exception and its message (masked), the
    innermost function, the failed tests.

    Without this, plain delta debugging drifts: shrinking a crash in a JSON parser happily ends at an empty file,
    which also exits 1, but with a syntax error, a different and much easier bug. The message matters where no
    function is printed (pytest's tracebacks): there "TypeError" alone let a diff drift from the real check to
    `__init__() takes 1 positional argument` (measured on the README's pytest regression, issue 15412). Every line of
    a message counts (a validator's `failed:` with the reason on the next line drifted to another reason). With no
    exception, a compiler-style diagnostic (`file:line[:col]: [fatal ]error: msg`, or rustc's `error[E0308]: msg`, or
    plain `error:`) takes its first match without the location, since compilers print the real error first and a
    summary (`1 error generated.`) last, plus the notes under it. Other programs get their last error-looking line
    that is not a count instead, masked, so a path or a number in it cannot split one failure in two. An exception
    raised from another one names that first one too (`RuntimeError: wrapper` from a ValueError and from a KeyError
    are two bugs).
    """
    return render(failure(text, inputs))


def render(parsed):
    """signature() from what failure() read (`parsed`, a Failure)."""
    said, causes, frames, tests, form = parsed
    if form == 'tests':
        return cut(' | '.join(f'{name}: {render(sub)}' if sub else name for name, sub in said), 600)
    if form == 'diagnostic':
        kind, message = diagnostic(said)
        return cut(f'{kind}: {mask(message)}', 200)
    if form in ('line', 'code', 'summary', 'last'):
        tail = (' at ' + frames[0]) if frames else ''
        return cut(mask(' '.join(line.strip() for line in said)), 200) + tail
    parts = [summary(said)] if said else []
    return ' '.join(parts + ['in ' + f for f in frames] + [f'(from {summary(c)})' for c in causes[-1:]] + tests)


def strict(text, source, inputs=None):
    """The fingerprint of the final check, which must match too before an answer is called verified: what signature()
    names, in full. Every line of each message, every exception of a chain, no cut at 120 characters, and quoted
    text of any length kept unless it was copied from the input (`source`): only paths, ids, numbers (but statuses),
    and that copied text are masked, each message cut at 2,000 characters. Missing keys stay verbatim (never `<in>`).
    A Whole: what each <in> stands for goes with it. `source`: the input's text, or a Source made of it."""
    return render_in_full(failure(text, inputs), source if isinstance(source, Source) else prepared(source))


@functools.lru_cache(maxsize=4)
def prepared(text):
    """A Source of the input's text, made once per text."""
    return Source(text)


def render_in_full(parsed, source):
    """strict() from what failure() read (`parsed`), with `source` a Source."""
    said, causes, frames, tests, form = parsed
    echoes = []

    def masked_in_full(statement):
        name, _ = named(statement) if statement else (None, '')
        is_key = bool(name and MISSING_KEY_ERROR.search(name))
        text = mask(' '.join(line.strip() for line in statement if line.strip()), source, 2000, key_error=is_key)
        echoes.extend(text.echoes)
        return text
    if form == 'tests':
        parts = []
        for name, sub in said:
            if sub:
                full = render_in_full(sub, source)
                echoes.extend(full.echoes)
                parts.append(f'{name}: {full}')
            else:
                parts.append(name)
        return Whole(' | '.join(parts), echoes)
    if form == 'diagnostic':
        kind, message = diagnostic(said)
        return Whole(f'{kind}: {masked_in_full([message])}', echoes)
    if form in ('line', 'code', 'summary', 'last'):
        tail = (' at ' + frames[0]) if frames else ''
        text = masked_in_full(said)
        return Whole(text + tail, text.echoes) if tail else text
    parts = [masked_in_full(said)] if said else []
    return Whole(' '.join(parts + ['in ' + frame for frame in frames]
                          + [f'(from {masked_in_full(cause)})' for cause in causes] + tests), echoes)


def as_printed(parsed):
    """What failure() read (`parsed`) as the program printed it, on one line, cut to 300 characters: for a person
    comparing two errors, which masked could read the same (`KeyError: <in>` for each of two keys)."""
    said, causes, frames, tests, form = parsed
    if form == 'tests':
        return cut(' | '.join(f'{name}: {as_printed(sub)}' if sub else name for name, sub in said), 300)

    def line(statement):
        return ' '.join(part.strip() for part in statement if part.strip())
    return cut(' '.join([line(said)] * bool(said) + ['in ' + f for f in frames] + [f'(from {line(c)})' for c in causes]
                        + tests), 300)


def whole_alike(target, whole):
    """Does a strict fingerprint match the target's? The same text, and at each <in> the answer's copy of the input is
    the target's, or what is left of it once the input shrank: its characters in order, some left out ('BAD' of
    'aaaBADbbb', 'n1 BAD' of 'n1 n2 BAD'). A value found anywhere in the input would not do: when the input names
    both keys, an answer failing on the other key would read as verified, and in a diff of code, which names every
    key it looks up, always."""
    if whole is None or whole != target:
        return False
    return len(whole.echoes) == len(target.echoes) and all(
        remains_of(echo, of) for echo, of in zip(whole.echoes, target.echoes))


def remains_of(part, whole):
    """Is `part` what is left of `whole` with some of its characters taken out?"""
    rest = iter(whole)
    return all(char in rest for char in part)


@functools.lru_cache(maxsize=64)
def with_any_quote(target):
    """The target as a pattern in which each <str> matches any quoted text (or <str>)."""
    return re.compile(rf'(?:<str>|{QUOTED.pattern})'.join(re.escape(part) for part in target.split('<str>')))


def same(target, outcome):
    """Does a run end as the target did, by its signature? Where the target reads <str> (quoted text too long to be a
    key), any quoted text will do: a message that quotes its input shrinks with it (an input quoted in 40 characters
    read as a key, and the answer stopped at 41 bytes around the 3 that mattered)."""
    return outcome == target or ('<str>' in target and with_any_quote(target).fullmatch(outcome) is not None)


def same_in_full(target, outcome):
    """same(), and a strict fingerprint that matches the target's too (whole_alike). Where the target has none (its
    whole error changed from run to run), the very same fingerprint: same()'s wildcard is safe only with the strict
    check behind it. Without it, `KeyError: <str>` (a long message) took a 0-byte answer's `KeyError: 'currency'`."""
    if target.full is None:
        return outcome == target
    return same(target, outcome) and whole_alike(target.full, outcome.full)


def in_full(outcome):
    """An outcome's strict fingerprint and what its <in>s stand for: two runs alike to the letter have the same."""
    return outcome.full, () if outcome.full is None else outcome.full.echoes


def fails_otherwise(target, outcomes):
    """The first of an answer's runs that ends as the target by its signature but not in full, when every run ends
    as the target by its signature; else None (a flaky answer is no reason to search again)."""
    if all(same(target, outcome) for outcome in outcomes):
        return next((outcome for outcome in outcomes if not same_in_full(target, outcome)), None)
    return None


def differs(target):
    """How an answer that fails as the target by its fingerprint can still differ, for the NOT verified line."""
    return 'with another whole error' if target.full is not None else 'not exactly'


def two_errors(target, outcome):
    """The original's error and an answer's as printed, one under the other, for a person to compare."""
    def readable(outcome):
        return outcome.printed or cut(outcome.full or outcome, 300)
    return f'  original: {readable(target)}\n  answer:   {readable(outcome)}'
