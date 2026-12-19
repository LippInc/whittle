"""shrink FILE: the smallest part of one input file that still fails the same way."""
import contextlib
import os
import pathlib
import re
import sys

from .masking import Source
from .output import InputScope
from .fingerprint import differs, fails_otherwise, same, same_in_full, two_errors
from .runner import decoded
from .files import regular, write_file
from .workspace import stage
from .search import reduce
from .rounds import bracket_rounds, each, nested
from .checking import hint, search_again, trust


DANGLING = re.compile(rb'(?<=[(\[{])(\s*)(?:,\s*)+|,(?=\s*[,)\]}])')  # commas after an opener, or before a closer/comma


def shrink(args, runner):
    """Shrink one input file. Rounds go from coarse to fine (blocks by indentation level, shallow to deep, then lines,
    then tokens), each working on what the last one kept; the candidate keeps the file's name, extension included.

    Removing the last item of a list leaves a comma before the closing bracket, which JSON and most formats reject,
    so `glue` drops such dangling commas from every candidate, unless the original file has some of its own (Python
    tuples, CSV), which are left exactly as written. On the JSON fixture: 24 bytes in 356 runs instead of 38 in 941.
    There is no byte round: on the JSON fixture it removed nothing and cost 13 % of the runs (measured 2026-12-18).
    The answer goes to FILE.whittled.EXT: FILE.min.EXT is often a real minified file that must not be overwritten.
    """
    path = args.inputs[0]
    if os.path.isdir(path):
        raise SystemExit(f'whittle: {path} is a folder; shrink takes one file (diff GOOD BAD compares two folders)')
    regular(path)
    original = pathlib.Path(path).read_bytes()
    name = os.path.basename(path)
    keep_commas = bool(DANGLING.search(original))
    stem, ext = os.path.splitext(path)
    out = pathlib.Path(f'{stem}.whittled{ext}')  # crash.json -> crash.whittled.json
    if out.exists() and not (out.is_file() and os.access(out, os.W_OK)):  # found before the search, not after it: a
        raise SystemExit(f'whittle: the answer goes to {out}, which is a folder or read-only, or a pipe or a device; '
                         'move it out of the way')  # a pipe no one reads (mkfifo) hung whittle at its first save

    def glue(units):
        """A candidate's bytes from its units, without the dangling commas a removal left behind."""
        data = b''.join(units)
        return data if keep_commas else DANGLING.sub(rb'\1', data)

    def attempt(data):
        folder = stage(runner, {name: data})
        return runner.run(os.path.join(folder, name))

    def tokens(kept):
        """Every run of letters, of digits or of spaces, and every other byte, is a unit (so `line_137421_BOOM_xx`
        can shrink to `BOOM`; as one word it could only go whole). A run of letters or digits longer than 64 is cut into
        pieces of 64 (a run of blanks is not: on 100 KB of them that made no difference)."""
        return each(re.findall(rb'[A-Za-z]{1,64}|[0-9]{1,64}|\s+|[^A-Za-z0-9\s]', glue(kept)))

    def letters(kept):
        """The last round: a run of more than 16 letters, digits or blanks left (`aaa...BOOM...bbb`, a word the token
        round could only keep whole; a tab inside 100 KB of spaces) is split into its bytes, so a culprit inside it
        shrinks to itself. Other tokens stay units. With no such run left the round has nothing to remove and runs
        nothing."""
        units = re.findall(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]', glue(kept))
        long = [len(unit) > 16 and (unit.isalnum() or unit.isspace()) for unit in units]
        if not any(long):
            return [(units, False)]
        return [([piece], True) for unit, split in zip(units, long)
                for piece in ([unit[i:i + 1] for i in range(len(unit))] if split else [unit])]

    def fails(kept):
        return alike(target, attempt(glue(kept))[0])

    def checkpoint(data):
        with contextlib.suppress(OSError):  # a locked or unwritable answer file never aborts the search
            write_file(out, data)

    def save(kept):
        checkpoint(glue(kept))

    def bare(kept):
        """After the search: only the tokens whose removal leaves a dangling comma (which the tidy took away, so the
        removal was tried as `KEEP}`), each to be tried as it is. Other removals were tried already."""
        return [([unit], bool(DANGLING.search(b''.join(kept[max(0, i - 2):i] + kept[i + 1:i + 3]))))
                for i, unit in enumerate(kept)]

    def fails_bare(kept):
        return alike(target, attempt(b''.join(kept))[0])

    def save_bare(kept):
        checkpoint(b''.join(kept))

    def search():
        """Shrink the original as far as runs that end `alike` the target allow: the rounds, then the comma pass."""
        lines = original.splitlines(True)
        kept = reduce(runner, nested(lines) + [each], lines, fails, save)
        if not runner.stopped:
            b_rounds = bracket_rounds(glue(kept))
            if b_rounds:
                kept = reduce(runner, b_rounds, [glue(kept)], fails, save)
        if not runner.stopped:
            kept = reduce(runner, [tokens, letters], kept, fails, save)
        data = glue(kept)
        if not keep_commas and not runner.stopped:  # a removal the tidy changed may fail as it is: `KEEP,}`, not `KEEP}`
            units = re.findall(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]', data)
            kept = reduce(runner, [bare], units, fails_bare, save_bare)
            if len(kept) < len(units) and not runner.stopped:  # one went as it is: now 1-minimal without the tidy too
                kept = reduce(runner, [each], kept, fails_bare, save_bare)
            data = b''.join(kept)
        return data

    runner.source = Source(decoded(original))
    runner.inputs = InputScope(runner.temp, paths=[path, out], names=[name, out.name])
    target = trust(runner, args, path, attempt, original)
    basis = getattr(target, 'basis', None)
    target_note = f'; compared by {basis}' if basis else ''
    print(f'target: {target}  (the same in {args.runs}/{args.runs} runs{target_note})')
    replaced = ' (replacing the file that was there)' if out.exists() else ''
    alike = same if getattr(target, 'full', None) is not None else same_in_full  # the search compares signatures
    save_error, kept_name = None, False
    while True:  # (exactly when there is no strict fingerprint: --match, a timeout too); the check, strict ones too
        data = search()
        searched = len(runner.runs)  # the runs that found it, as diff counts them; the check's runs are the N/N below
        if runner.interrupted:
            ended = []
            try:
                write_file(out, data)
            except OSError as error:
                save_error = error
            break
        save_error = None
        try:
            write_file(out, data)
        except OSError as error:
            save_error = error
            ended = [fp for fp, _ in runner.repeat(attempt, data)]
            break

        def run_saved(saved_path):
            """The saved answer under its own name, and inside its own `.whittled` folder once it keeps the original
            name (a tool may care: javac, rustc), in a run folder like every other run's: never in the user's folder,
            where what a run makes beside it would stay and reach the next run."""
            relative = f'{saved_path.parent.name}/{saved_path.name}' if kept_name else saved_path.name
            folder = stage(runner, {relative: data})
            return runner.run(os.path.join(folder, *relative.split('/')))

        ended = [fp for fp, _ in runner.repeat(run_saved, out)]
        if sum(same_in_full(target, fp) for fp in ended) == args.runs:
            break
        probe = attempt(data)[0]
        if not kept_name and same_in_full(target, probe):
            # Content fails as target under the original name, only the `.whittled.` filename broke the tool (javac, rustc)
            if not replaced:
                with contextlib.suppress(OSError):
                    out.unlink()
            alt_dir = pathlib.Path(f'{stem}.whittled')
            if alt_dir.exists() and not alt_dir.is_dir():
                alt_dir = pathlib.Path(f'{stem}.whittled.d')
            alt_out = alt_dir / name
            alt_replaced = ' (replacing the file that was there)' if alt_out.exists() else ''
            try:
                alt_dir.mkdir(parents=True, exist_ok=True)
                write_file(alt_out, data)
            except OSError as error:
                save_error = error
                break
            out, replaced, kept_name = alt_out, alt_replaced, True
            runner.inputs.add_path(alt_out)
            ended = [fp for fp, _ in runner.repeat(run_saved, out)]
            break
        if alike is not same_in_full and same(target, probe) and not all(same(target, fp) for fp in ended):
            ended = [probe] + [fp for fp, _ in runner.repeat(attempt, data)][:args.runs - 1]
        if alike is same_in_full or search_again(runner, attempt, original, target, ended, f'{len(data):,} bytes') is None:
            break
        alike = same_in_full  # once: a second answer that fails otherwise is NOT verified
    other = fails_otherwise(target, ended) if not runner.interrupted else None
    confirmed = sum(same_in_full(target, fp) for fp in ended)
    kept_note = ' (kept original name)' if kept_name else ''
    where = '; not saved' if save_error else f'; saved to {out}{kept_note}{replaced}'
    vtag = f'verified (by {basis})' if basis else 'verified'
    print(f'{len(original):,} bytes -> {len(data):,} bytes ({100 * len(data) / max(1, len(original)):.3g} %) in '
          f'{searched} runs{where}\n'
          + (f'not verified: stopped by {runner.why}' if runner.interrupted else
             f'{vtag}: fails as the target in {confirmed}/{args.runs} runs' if confirmed == args.runs else
             f'NOT verified: the answer fails as the target by its fingerprint in {args.runs}/{args.runs} runs, but '
             f'{differs(target)}:\n{two_errors(target, other)}' if other is not None else
             f'NOT verified: the answer fails as the target in {confirmed}/{args.runs} runs, so the failure is flaky '
             '(`whittle check` shows how often) or depends on something outside the input'))
    if not data and confirmed == args.runs:  # say so: an answer of nothing reads like a bug in whittle otherwise
        print('an empty input fails the same way, so this failure does not depend on the input' + hint(runner, target))
    if len(data) <= 400 or save_error:  # never lose the answer when saving failed
        print('---\n' + data.decode('utf-8', 'replace').replace('\r\n', '\n'))  # print writes \n as \r\n on Windows
    if save_error:
        print(f'whittle: could not write {out}: {save_error.strerror or save_error}', file=sys.stderr)
    return 130 if runner.interrupted else 0 if confirmed == args.runs and not save_error else 1
