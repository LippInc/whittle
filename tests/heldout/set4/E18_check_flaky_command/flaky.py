import random
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    lines = [ln.strip() for ln in handle.read().splitlines()]
lines = [ln for ln in lines if ln and not ln.startswith("#")]

# the session check asks a server that refuses about one answer in three
if "session=expired" in lines and random.random() < 0.35:
    raise KeyError("session")

print(f"{len(lines)} lines")
