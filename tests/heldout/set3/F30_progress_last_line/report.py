import sys

path = sys.argv[1]
bad = 0
with open(path, encoding="utf-8") as fh:
    for raw in fh:
        line = raw.strip()
        if not line:
            continue
        name, _, raw_value = line.partition("=")
        print(f"checking {name}...")
        try:
            value = int(raw_value)
        except ValueError:
            bad += 1
            continue
        if value <= 0:
            bad += 1
print("all checks passed" if bad == 0 else "RESULT: FAILED")
sys.exit(0 if bad == 0 else 1)
