#!/bin/bash
exec patch --batch -p1 --dry-run -i "$1"
