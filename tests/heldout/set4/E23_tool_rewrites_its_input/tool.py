import sys
from pathlib import Path

path = Path(sys.argv[1])
lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines()]
# the tool normalizes its input in place before it checks it
kept = [ln for ln in lines if ln and not ln.startswith("#")]
path.write_text("\n".join(kept) + "\n", encoding="utf-8")

for line in kept:
    if line.startswith("qty="):
        value = int(line[4:])
        if value < 0:
            raise ValueError(f"negative quantity: {value}")

print(f"{len(kept)} lines")
