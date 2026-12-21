"""Re-run the held-out cases with this checkout's whittle and print what it says now next to the grade in grades.tsv.

  python3 tests/heldout/rerun.py                 every case this machine can run
  python3 tests/heldout/rerun.py set6 H0         only cases whose set/name contains every word given
  options: --cap SECONDS (default 900, then the try counts as a timeout), --any-os, --keep DIR (keep the outputs)

Each case runs in a fresh temporary copy laid out as it was first run (cases/<name> beside build/whittle.py), so
nothing in this folder changes. A case is skipped, and listed, when it was graded on the other OS family (cmd.txt
starting with WSL = Linux) or a tool it needs is not installed. Cases with a build.sh are built first, and a setup.sh
is run first (Linux): it puts back the file modes and links git does not keep.

The grade is a reading, not a string match: whittle's answer (the .whittled. or .unverified. file and its last lines)
against the case's expected.txt, which was written before the case first ran. This script prints both to make that
reading quick; it does not grade.
"""
import os, re, shlex, shutil, signal, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
WINDOWS = os.name == 'nt'


def grades():
    found = {}
    with open(os.path.join(HERE, 'grades.tsv'), encoding='utf-8') as table:
        rows = [line.rstrip('\n').split('\t') for line in table if line.strip() and not line.startswith('#')]
    for row in rows[1:]:
        found[row[0] + '/' + row[1]] = row
    return found


def needs(case, command):
    """What the case needs that this machine lacks, or ''."""
    tool_part = command.split(' -- ', 1)[1] if ' -- ' in command else ''
    try:
        words = shlex.split(tool_part, posix=not WINDOWS)
    except ValueError:  # a quote the shell reads differently: let the run show what happens
        return ''
    if not words:
        return ''
    tool = words[0]
    if tool in ('python', 'python3'):
        if len(words) > 2 and words[1] == '-m':
            probe = subprocess.run([sys.executable, '-c', 'import ' + words[2]], capture_output=True)
            return '' if probe.returncode == 0 else 'python module ' + words[2]
        return ''
    if os.path.exists(os.path.join(case, tool)) or tool.startswith('./') and os.path.exists(
            os.path.join(case, 'build.sh')):
        return ''
    return '' if shutil.which(tool) else tool


def stop_tree(process):
    if WINDOWS:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGKILL)


def run(command, cwd, cap):
    started = time.time()
    if WINDOWS:
        process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    else:
        process = subprocess.Popen(['bash', '-c', command], cwd=cwd, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    try:
        output, _ = process.communicate(timeout=cap)
        code = process.returncode
    except subprocess.TimeoutExpired:
        stop_tree(process)
        output, _ = process.communicate()
        code = 'timeout'
    return output.decode('utf-8', 'replace'), code, time.time() - started


def status(output):
    lines = output.splitlines()
    if any(line.startswith('NOT verified') for line in lines):
        return 'not verified'
    if any(line.startswith('verified') for line in lines):
        return 'verified'
    return 'no answer'


def main():
    args, words, cap, any_os, keep = sys.argv[1:], [], 900, False, None
    while args:
        arg = args.pop(0)
        if arg == '--cap':
            cap = int(args.pop(0))
        elif arg == '--any-os':
            any_os = True
        elif arg == '--keep':
            keep = os.path.abspath(args.pop(0))
        else:
            words.append(arg)
    table = grades()
    root = keep or tempfile.mkdtemp(prefix='whittle-heldout-')
    build = os.path.join(root, 'build')
    if not os.path.isdir(build):
        os.makedirs(build)
        shutil.copy2(os.path.join(REPO, 'whittle.py'), build)
        shutil.copytree(os.path.join(REPO, 'whittlelib'), os.path.join(build, 'whittlelib'),
                        ignore=shutil.ignore_patterns('__pycache__'))
    ran, skipped = [], []
    for set_name in sorted(n for n in os.listdir(HERE) if re.fullmatch(r'set\d+', n)):
        for name in sorted(os.listdir(os.path.join(HERE, set_name))):
            key, source = set_name + '/' + name, os.path.join(HERE, set_name, name)
            if not all(word in key for word in words):
                continue
            lines = [line for line in open(os.path.join(source, 'cmd.txt'), encoding='utf-8').read().splitlines()
                     if line.strip()]
            linux, command = lines[0] == 'WSL', lines[-1]
            if linux == WINDOWS and not any_os:
                skipped.append((key, 'graded on ' + ('Linux' if linux else 'Windows')))
                continue
            missing = needs(source, command)
            if missing:
                skipped.append((key, 'needs ' + missing))
                continue
            case = os.path.join(root, 'cases', set_name + '-' + name)
            shutil.copytree(source, case)
            for folder, _, files in os.walk(case):
                if 'build.sh' in files and not WINDOWS:
                    subprocess.run(['sh', 'build.sh'], cwd=folder, capture_output=True)
            if os.path.isfile(os.path.join(case, 'setup.sh')) and not WINDOWS:  # what git does not keep: modes, links
                subprocess.run(['bash', 'setup.sh'], cwd=case, capture_output=True)
            launcher = re.match(r'(python3?) ', command)
            if launcher:
                command = (subprocess.list2cmdline([sys.executable]) if WINDOWS else shlex.quote(sys.executable)) \
                    + command[len(launcher.group(1)):]
            output, code, seconds = run(command, case, cap)
            with open(os.path.join(case, 'whittle-output.txt'), 'w', encoding='utf-8') as fh:
                fh.write(output)
            row = table.get(key, ['', '', '?', '?', '', 'no grade recorded'])
            now = status(output) if code != 'timeout' else 'timeout'
            answers = sorted(f for f in os.listdir(case) if '.whittled' in f or '.unverified' in f)
            ran.append(key)
            print(f'{key}: graded {row[3]} on {row[4]} | now {now}, exit {code}, {seconds:.0f} s'
                  + (f' | answer {", ".join(answers)}' if answers else ''))
            for line in [line for line in output.splitlines() if line.strip()][-3:]:
                print('    ' + line[:160])
    print(f'\n{len(ran)} cases ran, {len(skipped)} skipped; outputs and answers under {root}')
    for key, why in skipped:
        print(f'  skipped {key}: {why}')


if __name__ == '__main__':
    main()
