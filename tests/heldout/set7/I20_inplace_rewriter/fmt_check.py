import sys
p = sys.argv[1]
raw = open(p, 'r', encoding='utf-8').read()
formatted = '\n'.join(line.rstrip() for line in raw.splitlines()) + '\n'
if formatted != raw:
    open(p, 'w', encoding='utf-8', newline='\n').write(formatted)
if 'FORBIDDEN_MACRO' in formatted:
    raise ValueError('forbidden macro found')
print('formatted ok')
