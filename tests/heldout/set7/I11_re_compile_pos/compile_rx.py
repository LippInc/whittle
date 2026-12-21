import re, sys
pat = open(sys.argv[1], 'r', encoding='utf-8').read()
re.compile(pat, re.VERBOSE)
print('compiled')
