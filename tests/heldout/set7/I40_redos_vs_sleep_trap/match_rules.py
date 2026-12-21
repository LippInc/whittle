import re, sys, time
print('scanning rules...', flush=True)
pat = re.compile(r'^(a+)+$')
lines = [l.strip() for l in open(sys.argv[1], 'r', encoding='utf-8')]
for s in lines:
    pat.match(s)
for s in lines:
    if s == 'WAIT_BUG':
        time.sleep(30)
print('done')
