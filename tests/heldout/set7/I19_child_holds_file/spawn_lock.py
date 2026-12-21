import subprocess, sys, time
path = sys.argv[1]
holder = (
    'import sys, time; '
    'f = open(sys.argv[1], "rb"); '
    'time.sleep(1.5); '
    'f.close()'
)
subprocess.Popen(
    [sys.executable, '-c', holder, path],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
time.sleep(0.15)
text = open(path, 'r', encoding='utf-8').read()
if 'BOOM_LOCK' in text:
    raise RuntimeError('locked input failure triggered')
print('ok')
