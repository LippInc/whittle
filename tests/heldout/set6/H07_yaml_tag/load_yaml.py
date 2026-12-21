import sys
import yaml

path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    data = yaml.safe_load(f)


def walk(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            out.append(str(k))
            walk(v, out)
    elif isinstance(node, list):
        for v in node:
            walk(v, out)
    elif node is not None:
        out.append(str(node))


out = []
walk(data, out)
print("loaded", len(out), "values")
