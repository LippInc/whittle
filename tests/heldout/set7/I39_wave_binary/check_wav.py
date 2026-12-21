import sys, wave
with wave.open(sys.argv[1], 'rb') as w:
    print('frames:', w.getnframes())
