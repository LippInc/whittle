#!/usr/bin/env python3
"""whittle: find the smallest thing that still breaks it. This file is the command to run (`python whittle.py --help`
says how); the code is in the package whittlelib, whose __init__ maps its modules."""
import os
import sys

from whittlelib.cli import Output, main

if __name__ == '__main__':
    for stream in ('stdout', 'stderr'):  # closed when whittle started (`>&-`): what it says goes nowhere, and
        if getattr(sys, stream) is None:  # no traceback; taking the descriptor also keeps a later file off it
            setattr(sys, stream, open(os.devnull, 'w'))
    sys.stdout.reconfigure(errors='backslashreplace')  # show bytes the terminal cannot print instead of crashing
    sys.stdout = Output(sys.stdout)  # a reader that leaves early (`| head`) ends nothing
    sys.exit(main(as_program=True))
