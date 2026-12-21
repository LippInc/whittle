import sys
text = open(sys.argv[1], 'r', encoding='utf-8').read()
if 'TRIGGER_300' in text:
    print('FAILED', file=sys.stderr)
    sys.exit(300)
if 'T44' in text:
    print('FAILED', file=sys.stderr)
    sys.exit(44)
print('OK')
