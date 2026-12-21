import configparser
import sys

path = sys.argv[1]
cp = configparser.ConfigParser()
with open(path, encoding="utf-8") as f:
    cp.read_file(f)
print("sections:", ",".join(cp.sections()))
