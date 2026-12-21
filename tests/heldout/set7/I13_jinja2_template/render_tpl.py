import sys, jinja2
env = jinja2.Environment()
src = open(sys.argv[1], 'r', encoding='utf-8').read()
env.from_string(src)
print('ok')
