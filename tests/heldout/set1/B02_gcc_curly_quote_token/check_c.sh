#!/usr/bin/env bash
export LC_ALL=C.UTF-8
exec gcc -fsyntax-only "$1"
