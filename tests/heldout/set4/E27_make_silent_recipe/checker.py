import sys

first = 0
with open(sys.argv[1], encoding="utf-8") as handle:
    for raw in handle.read().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            if first == 0:
                first = 3
            continue
        key, value = line.split("=", 1)
        if key == "qty" and not value.isdigit() and first == 0:
            first = 2
sys.exit(first)
