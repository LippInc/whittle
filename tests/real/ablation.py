"""Measure what each design decision in whittle buys, by running whittle with that one decision undone.

    python3 tests/real/ablation.py [PYTEST_WORKDIR]
    python3 tests/real/ablation.py --help

Each row runs whittle.py in its own process. A variant that undoes a decision imports whittle and replaces one name
where whittlelib uses it before calling main(), so the code under test is the shipped file; nothing is copied or edited:

  as shipped        whittle as it is
  no blocks         no indentation-block rounds: lines and tokens only (shrink), changes and lines only (diff)
  no comma tidy     a comma left before a closing bracket stays, so removing the last item of a list fails
  type only         a failure keeps its exception's type but not its message, in the signature and the whole error
  --any-failure     every non-zero exit counts as the same failure (what plain delta debugging does)
  -j 1              one run at a time: the answer must be identical, only the time changes

Targets: the price list (tests/fixtures), the synthetic mailbox (made here, then removed) and, when PYTEST_WORKDIR
(default ../pytest-15412, made by run_15412.py) exists, the pytest commit that git bisect names. Prints one row
per run: what was kept, how many runs it took, the time, and the failure it ended on.
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import textwrap
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests' / 'fixtures'
PATCHES = {  # variant -> Python run in the child before whittle.main
    'as shipped': '',
    'no blocks': 'whittlelib.shrink.nested = whittlelib.diff.nested = lambda units, line=None: []',
    # replaces shrink.DANGLING, which finds the commas a removal leaves behind; the new pattern finds none, and keeps
    # the one group that the code's `DANGLING.sub(rb'\1', ...)` reads (a pattern without it made every run crash)
    'no comma tidy': "whittlelib.shrink.DANGLING = re.compile(rb'(?!)(\\s*)')",
    # replaces fingerprint.single_failure, which reads every failure (a whole run's or one test's), by one that keeps only
    # each exception's name: what the signature and the strict fingerprint then compare is the type without its message
    'type only': "fp = whittlelib.fingerprint; read = fp.single_failure; kind = lambda s: fp.named(s)[0] or s[0]; "
                 "fp.single_failure = lambda *a: (lambda f: f._replace(said=[kind(f.said)], "
                 "causes=[[kind(c)] for c in f.causes if c]) if f.form == 'exception' and f.said else f)(read(*a))",
}
CULPRIT = 'c95e8a759fda80e97097d4776cfca2bfab9f9c77'  # git bisect's answer in run_15412: 'approx: improve typing'


def whittle(variant, argv, cwd=ROOT, python=sys.executable):
    """Run whittle once with one decision undone; return (summary, target, seconds)."""
    code = (f'import re, sys; sys.path.insert(0, {str(ROOT)!r}); import whittle, whittlelib.shrink, whittlelib.diff, whittlelib.fingerprint; {PATCHES.get(variant, "")}\n'
            f'sys.exit(whittle.main({argv!r}))')
    start = time.monotonic()
    done = subprocess.run([python, '-c', code], cwd=cwd, capture_output=True, text=True, errors='replace')
    out = done.stdout + done.stderr
    found = re.search(r'-> ([\d,]+ bytes) .* in ([\d,]+ runs)|(\d+ of \d+) changes cause it \(([\d,]+ runs)\)', out)
    summary = ', '.join(g for g in found.groups() if g) if found else out.strip().splitlines()[-1][:80]
    target = re.search(r'^target: (.+?)  \(', out, re.M)
    return summary, target[1] if target else '-', time.monotonic() - start


def row(target, variant, result):
    summary, ended, seconds = result
    print(f'{target:<9} {variant:<14} {summary:<26} {seconds:6.1f} s   {textwrap.shorten(ended, 48, placeholder="...")}', flush=True)


def main(argv):
    parser = argparse.ArgumentParser(description='Run whittle with one design decision undone at a time and print what it cost.')
    parser.add_argument('pytest_workdir', nargs='?', default=str(ROOT.parent / 'pytest-15412'),
                        help='the pytest clone that tests/real/run_15412.py makes; without it the pytest rows are skipped')
    args = parser.parse_args(argv)
    py = sys.executable
    print(f"{'target':<9} {'variant':<14} {'kept, in how many runs':<26} {'time':>8}   the failure it ended on", flush=True)
    prices = [str(FIXTURES / 'prices.json'), '--', py, str(FIXTURES / 'price.py'), '{}']
    for variant in ('as shipped', 'no blocks', 'no comma tidy', 'type only'):
        row('prices', variant, whittle(variant, ['shrink'] + prices))
    row('prices', '--any-failure', whittle('', ['shrink', '--any-failure'] + prices))
    row('prices', '-j 1', whittle('', ['shrink', '-j', '1'] + prices))
    mbox = ROOT / 'ablation.mbox'
    subprocess.run([py, str(FIXTURES / 'make_mailbox.py'), str(mbox)], check=True, capture_output=True)
    try:
        mail = [str(mbox), '--', py, str(FIXTURES / 'mailstats.py'), '{}']
        for variant in ('as shipped', 'no blocks', 'type only'):
            row('mailbox', variant, whittle(variant, ['shrink'] + mail))
        row('mailbox', '--any-failure', whittle('', ['shrink', '--any-failure'] + mail))
    finally:
        for path in (mbox, ROOT / 'ablation.whittled.mbox'):
            path.unlink(missing_ok=True)
    for path in (FIXTURES / 'prices.whittled.json',):
        path.unlink(missing_ok=True)
    work = pathlib.Path(args.pytest_workdir).resolve()
    venv_py = work / 'venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not venv_py.exists():
        print(f'pytest rows skipped: no {work} (run tests/real/run_15412.py first)')
        return 0
    check = [str(ROOT / 'tests' / 'real' / 'check_15412.py')]
    for variant in ('as shipped', 'no blocks', 'type only'):
        row('pytest', variant, whittle(variant, ['diff', CULPRIT + '^', CULPRIT, '--', str(venv_py)] + check,
                                       cwd=work / 'pytest', python=str(venv_py)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
