#!/bin/sh
set -e
gcc -O0 -g -fsanitize=address -o copy copy.c
