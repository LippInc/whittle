"""Fixture: a linter in ESLint's format, where the error line comes first and a count of problems last
(`✖ 1 problem (1 error, 0 warnings)`, the same for every problem)."""
import sys

path = sys.argv[1]
text = open(path, encoding='utf-8').read()
errors = [(1, 1, 'Empty source file', 'no-empty-file')] if not text.strip() else [
    (n, line.index('eval(') + 1, 'eval can be harmful', 'no-eval')
    for n, line in enumerate(text.splitlines(), 1) if 'eval(' in line]
if errors:
    sys.stdout.reconfigure(encoding='utf-8')
    print(path)
    for n, col, message, rule in errors:
        print(f'  {n}:{col}  error  {message}  {rule}')
    print(f'\n\u2716 {len(errors)} problem ({len(errors)} error, 0 warnings)')
    sys.exit(1)
