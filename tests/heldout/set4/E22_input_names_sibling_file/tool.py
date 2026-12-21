import sys
from pathlib import Path

input_path = Path(sys.argv[1])
for raw in input_path.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    if line.startswith("load "):
        rel = line[5:]
        # every manifest names rule files that sit beside it
        rule_path = input_path.parent / rel
        for rule in rule_path.read_text(encoding="utf-8").splitlines():
            if rule.strip() == "reject: negative stock":
                raise ValueError("negative stock rule in " + rel)
print("manifest checked")
