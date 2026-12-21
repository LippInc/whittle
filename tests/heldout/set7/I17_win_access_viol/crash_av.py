import ctypes, sys
with open(sys.argv[1], 'r', encoding='utf-8') as f:
    for line in f:
        s = line.strip()
        if s == 'DEREF_NULL':
            _ = ctypes.c_int.from_address(0).value
        elif s == 'EXIT_ONE':
            sys.exit(1)
print('ok')
