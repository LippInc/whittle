#!/bin/sh
set -e
gcc -O0 -g -o calc_bin calc.c
./calc_bin data.txt
