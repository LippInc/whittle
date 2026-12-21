import sys
sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
lines = open(sys.argv[1], 'r', encoding='utf-8').read().splitlines()
for i, line in enumerate(lines, 1):
    pct = int(i * 100 / max(len(lines), 1))
    sys.stdout.write(f'\x1b[36m\rT\u00f6\u00f6tlemine {pct}%...\x1b[0m')
    sys.stdout.flush()
    if 'p\u00e4ring' in line:
        sys.stderr.write(f'\x1b[33mHoiatus: aeglane p\u00e4ring real {i}\x1b[0m\n')
        sys.stderr.flush()
    if '\u00f5unapuu_viga' in line:
        sys.stderr.write(f'\n\x1b[31mViga: vigane v\u00e4\u00e4rtus \u201e\u00f5unapuu\u201c real {i}\x1b[0m\nL\u00f5petatud veaga\n')
        sys.exit(1)
    if 'ploom' in line:
        sys.stderr.write(f'\n\x1b[31mViga: vigane v\u00e4\u00e4rtus \u201eploom\u201c real {i}\x1b[0m\nL\u00f5petatud veaga\n')
        sys.exit(1)
print('\nValmis')
