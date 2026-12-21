import sys

path = sys.argv[1]
ok = True
try:
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep or not value.lstrip("-").isdigit():
                ok = False
except OSError:
    ok = False
sys.exit(0 if ok else 1)
