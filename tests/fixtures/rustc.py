"""Fixture: errors in rustc's format, where the first line is the same for two bugs and what tells them apart is
printed under it (`^^^^ expected ...`, `= note: ...`)."""
import sys

path = sys.argv[1]
text = open(path, encoding='utf-8').read()
if not text.strip():
    sys.exit(f'error[E0308]: mismatched types\n --> {path}:1:1\n  |\n  = note: expected `main`, found empty crate\n\n'
             'error: aborting due to 1 previous error')
if 'BAD_FLOAT' in text:
    sys.exit(f'error[E0308]: mismatched types\n --> {path}:12:18\n   |\n12 |     let x: i32 = 3.14;\n'
             '   |                  ^^^^ expected `i32`, found floating-point number\n\n'
             'error: aborting due to 1 previous error')
