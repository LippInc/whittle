"""Re-run every command whose output README.md quotes, on the code as it is now, and put the real output back in.

    python3 tests/real/readme_runs.py              run every block, rewrite README.md, then check its numbers
    python3 tests/real/readme_runs.py prices hook  run only the named blocks (the others keep their last output)
    python3 tests/real/readme_runs.py --check      run nothing and write nothing; only check the numbers

A quoted run in README.md sits between `<!-- run NAME -->` and `<!-- end NAME -->`. NAME's commands (RUNS below) run
from the repository root, one after another, without a shell; the block becomes a code block holding each command
(as `$ ...`), everything it printed, and how long it took. `python3` in a command means the Python running this
script, and the home folder prints as ~. The full output also goes to docs/runs/NAME.txt; a block may show only its
last lines (KEEP) or first lines (FIRST), the file always has all of it.

The check is what keeps the prose honest: every number in README.md outside code (fenced blocks, `inline code`,
comments and link targets) must appear in one of docs/runs/*.txt, or be listed in FACTS (numbers that describe
the tool or the contest, not results). A number typed by hand that no run printed fails the check.
"""
import pathlib
import re
import shlex
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
README, RUNS_DIR = ROOT / 'README.md', ROOT / 'docs' / 'runs'
RUNS = {
    'tests': ['python3 -m unittest discover -s tests'],
    'prices': ['python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/price.py {}'],
    'mailbox': ['python3 tests/fixtures/make_mailbox.py list.mbox',
                'python3 whittle.py shrink list.mbox -- python3 tests/fixtures/mailstats.py {}',
                'python3 whittle.py shrink list.mbox --any-failure -- python3 tests/fixtures/mailstats.py {}'],
    'hook': ['python3 tests/real/hook_env.py'],
    'pytest': ['python3 tests/real/run_15412.py ../pytest-15412'],
    'check': ['python3 whittle.py check --runs 12 -- python3 tests/fixtures/flaky.py counter.txt'],
    'bad': ['python3 whittle.py shrink tests/fixtures/prices.json -- python3 -c pass',
            'python3 whittle.py shrink tests/fixtures/prices.json -- python3 tests/fixtures/flaky.py counter.txt',
            'python3 whittle.py diff v0.1 v0.2 -- python3 tests/fixtures/price.py {}'],
    'survey': ['python3 tests/real/hostile_survey.py'],
    'ablation': ['python3 tests/real/ablation.py ../pytest-15412'],
    'mutate': ['python3 tests/real/mutate.py .'],
}
KEEP = {'tests': 3, 'pytest': '$ python whittle.py', 'survey': 1, 'mutate': 2}  # README shows only the last N lines, or from
# the last line that starts with this text (unittest prints a dot per test; the pytest script prints a clone, a bisect and
# two runs; mutate prints a line per planted bug, then how many its tests caught, which the last two lines show with the time)
FIRST = {'ablation': 7}  # README shows only the command and its first N lines: the table's header and the price list's six rows
MADE = ['list.mbox', 'list.whittled.mbox', 'counter.txt', 'tests/fixtures/prices.whittled.json']  # removed after the runs
FACTS = {'2002', '3.9', '3', '15412', '159621', '151857', '50', '1', '2', '8', '0', '10', '20', '40', '64', '100',
         '130', '16', '11', '100,000', '256', '120', '2,000', '70', '128', '96', '6', '15', '106', '17', '30',
         '28', '232', '32', '42', '39', '23', '5.5', '5.3', '211', '9'}
# 5.5 and 5.3: the model versions in 'How AI tools were used' (Opus 5.5, GLM-5.3)
# 211 / 12 / 9 of 232: the held-out re-run on this build, one line per case in tests/heldout/grades.tsv
# 28 of 232 and each set's 'N of M' (32, 42, 39 tries): first contact of the eight held-out sets, judged outside this repo;
# 23: the blind planted bugs that ran (docs/blind-sample.md lists them; their run is outside this repo too)
# 30: the suite's minutes, measured on Windows with 22 threads (1,600 s quiet, 2,048 s beside five other heavy jobs)
# 70 and 128 + N: exit codes in the exit table (a bug in whittle; stopped by signal N); 96 / 6 / 4 of 106 and 15 / 1 / 1
# of 17: the held-out tallies, judged outside this repo (the held-out cases are not in it, so no run here prints them)
# not results: the paper's year (2002), the oldest Python (3.9), the default --runs (3), issue numbers, git's rename
# rule (50 %); the edge-case table's test sizes (10 units, a 20 MB file, 100 KB of blanks, the 100 % a test asserts), the
# 40-character cap on kept quoted keys, the 64 KB output tail, 130, the exit code after Ctrl-C; the 8 and 16 of UTF-8
# and UTF-16; 11 days, the --timeout cap; 100,000, the --runs cap; 256, the -j cap; 120, the characters of an unquoted
# message that count; 2,000, those of each message the final check compares; and the small counts the prose uses
# (0, 1, 2)
NUMBER = re.compile(r'(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w])')


def run_block(name):
    """Run one block's commands; return the text that goes in the README block (all of it goes to the file)."""
    parts, home = [], str(pathlib.Path.home())
    for command in RUNS[name]:
        words = [sys.executable if word == 'python3' else word for word in shlex.split(command)]
        start = time.monotonic()
        done = subprocess.run(words, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = done.stdout.decode('utf-8', 'replace').replace('\r\n', '\n').replace(home, '~')
        out = out.replace(home.replace('\\', '/'), '~').rstrip('\n')  # Windows prints it both ways (C:/Users/...)
        parts.append(f'$ {command}\n{out}\n[{time.monotonic() - start:.1f} s, exit {done.returncode}]')
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (RUNS_DIR / f'{name}.txt').write_text('\n'.join(parts) + '\n', encoding='utf-8')
    if name in KEEP or name in FIRST:
        parts = [shorten(part, KEEP.get(name), FIRST.get(name, 0)) for part in parts]
    return '\n'.join(parts)


def fill(readme, name, text):
    """`readme` with NAME's block holding `text` as a code block, or None when it has no such block. A block never
    filled yet (its end marker on the line right after its start) is one too."""
    block = re.compile(rf'(<!-- run {re.escape(name)} -->\n)(?:.*?\n)?(<!-- end {re.escape(name)} -->)', re.S)
    if not block.search(readme):
        return None
    return block.sub(lambda m: m[1] + '```\n' + text + '\n```\n' + m[2], readme)


def shorten(part, keep, first=0):
    """The command line, '...', then the last `keep` lines, or everything from the last line starting with `keep`; with
    `first`, the command line and that many lines after it."""
    lines = part.split('\n')
    if first:
        return '\n'.join(lines[:first + 1] + ['...'] * (len(lines) > first + 1))
    if isinstance(keep, int):
        start = len(lines) - keep
    else:
        start = max(i for i, line in enumerate(lines) if line.startswith(keep))
    return '\n'.join(lines[:1] + ['...'] * (start > 1) + lines[max(start, 1):])


def prose_numbers(text):
    """The numbers a reader takes as results: everything outside code, comments, link targets and list markers."""
    for pattern in (r'```.*?```', r'`[^`\n]*`', r'<!--.*?-->', r'\]\([^)]*\)', r'https?://\S+', r'(?m)^\s*\d+\. '):
        text = re.sub(pattern, ' ', text, flags=re.S)  # the last one: numbered-list markers
    return NUMBER.findall(text)


def check():
    """Every prose number must be in a run's output or in FACTS. Returns the list of numbers that are not."""
    outputs = '\n'.join(p.read_text(encoding='utf-8') for p in sorted(RUNS_DIR.glob('*.txt')))
    missing = [n for n in prose_numbers(README.read_text(encoding='utf-8'))
               if n not in FACTS and not re.search(rf'(?<![\w.,]){re.escape(n)}(?![\w]|[.,]\d)', outputs)]
    return sorted(set(missing), key=missing.index)


def main(argv):
    names = [] if argv == ['--check'] else argv or list(RUNS)
    if names:  # --check runs nothing and writes nothing
        rerun(names)
    missing, broken = check(), health()
    print('numbers check: ' + ('PASS' if not missing else 'FAIL, not printed by any run: ' + ', '.join(missing)))
    print('runs check: ' + ('PASS' if not broken else 'FAIL: ' + '; '.join(broken)))
    return 1 if missing or broken else 0


def rerun(names):
    """Run the named blocks and put their output into README.md and docs/runs; a full run also clears what no block owns."""
    readme = README.read_text(encoding='utf-8')
    for name in names:
        text = run_block(name)
        print(text, flush=True)
        filled = fill(readme, name, text)
        if filled is not None:
            readme = filled
        else:
            print(f'(README.md has no block for {name}; output kept in docs/runs/{name}.txt)')
    if set(names) == set(RUNS):  # a full run: outputs of blocks that no longer exist must not vouch for numbers
        for old in RUNS_DIR.glob('*.txt'):
            if old.stem not in RUNS:
                old.unlink()
    for path in MADE:
        (ROOT / path).unlink(missing_ok=True)
    with open(README, 'w', encoding='utf-8', newline='\n') as f:  # Path.write_text has no newline= before 3.10
        f.write(readme)


def health():
    """What the runs' own output says broke: the test run not OK, a survey case crashed, hung or wrong, a planted bug
    its tests missed, an ablation row that undoes nothing. The numbers check alone passes a survey of 73 of 76 when 76
    is printed. Returns what is wrong."""
    outputs = {p.stem: p.read_text(encoding='utf-8') for p in RUNS_DIR.glob('*.txt')}
    broken = [] if re.search(r'^OK\b', outputs.get('tests', ''), re.M) else ['the test run did not end OK']
    survey = re.findall(r'^survived (\d+) of (\d+); crashed (\d+); hung (\d+); wrong (\d+)', outputs.get('survey', ''), re.M)
    if not survey or survey[-1][0] != survey[-1][1] or any(int(n) for n in survey[-1][2:]):
        broken.append('survey: ' + (', '.join(survey[-1]) if survey else 'no summary line'))
    if 'mutate' in outputs:  # the two known-bad runs are checked once they have been made
        caught = re.findall(r'^(\d+) of (\d+) planted bugs caught', outputs['mutate'], re.M)
        if not caught or caught[-1][0] != caught[-1][1]:
            broken.append('mutate: ' + (' of '.join(caught[-1]) + ' planted bugs caught' if caught else 'no summary line'))
    if 'ablation' in outputs:  # a variant that undoes nothing would print the same row as the shipped code
        rows = {m[1]: (m[2], m[3]) for m in re.finditer(r'^prices +(as shipped|type only) +(.+?) +[\d.]+ s +(.*)$',
                                                         outputs['ablation'], re.M)}
        if 'as shipped' not in rows or rows['as shipped'] == rows.get('type only'):
            broken.append('ablation: the "type only" row on the price list is missing or equals "as shipped"')
    return broken


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
