import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'r') as zf:
    for name in zf.namelist():
        zf.read(name)
print('ok')
