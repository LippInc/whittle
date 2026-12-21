import re, sys, time
print('scanning rules...', flush=True)
pat = re.compile(r'^(a+)+$')
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    for line in f:
        s = line.strip()
        if s == 'PAUSE_FOREVER':
            time.sleep(30)
        pat.match(s)
print('done')
