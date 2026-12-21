import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    lines = [ln.strip() for ln in handle.read().splitlines()]

for line in lines:
    if line == "bad":
        raise ValueError("bad token")

print(f"{len(lines)} lines")
