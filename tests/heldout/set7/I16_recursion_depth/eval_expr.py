import ast, sys
sys.setrecursionlimit(120)
def depth_sum(node):
    if isinstance(node, list):
        return sum(depth_sum(x) for x in node)
    return int(node)
obj = ast.literal_eval(open(sys.argv[1], 'r', encoding='utf-8').read())
print('total:', depth_sum(obj))
