import sqlite3, sys

path = sys.argv[1]
con = sqlite3.connect(":memory:")
with open(path, encoding="utf-8") as f:
    sql = f.read()
con.executescript(sql)
print("ok")
