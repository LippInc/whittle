import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    for raw in handle.read().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        if key == "amount" and int(value) < 0:
            raise ValueError(f"amount must be a positive number, got {value}")
        if key == "count" and int(value) < 0:
            raise ValueError(f"count must be a positive number, got {value}")
print("ok")
