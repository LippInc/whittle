import sys
from pathlib import Path

path = Path(sys.argv[1])
with open("audit.log", "a", encoding="utf-8") as log:
    log.write(f"run on {path.name}\n")

raw = path.read_text(encoding="utf-8")
clean = "\n".join(line.rstrip() for line in raw.splitlines()) + "\n"
path.write_text(clean, encoding="utf-8")

for line in clean.splitlines():
    if not line.strip():
        continue
    name, _, amount = line.partition(",")
    value = float(amount)
    if value < 0:
        raise ValueError(f"negative amount in row {name}: {amount}")
    print(f"{name} ok: {value:.2f}")
print("normalized and valid")
