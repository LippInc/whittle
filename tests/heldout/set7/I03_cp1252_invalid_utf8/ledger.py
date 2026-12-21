import sys
with open(sys.argv[1], 'r', encoding='cp1252') as f:
    for i, raw in enumerate(f, 1):
        s = raw.strip()
        if not s:
            continue
        parts = s.split(';')
        if len(parts) < 2:
            raise ValueError('bad record format')
        amt = parts[1].strip()
        if amt.startswith('-€'):
            raise ValueError('negative euro amount')
print('ok')
