import gzip, sys
with gzip.open(sys.argv[1], 'rb') as f:
    data = f.read()
print('ok', len(data))
