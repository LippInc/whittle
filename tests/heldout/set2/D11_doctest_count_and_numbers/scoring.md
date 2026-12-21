# Scoring Guide

This document describes the arithmetic helpers used for tournament brackets.

## Basic Multiplication

Standard match multipliers scale base points directly:

>>> 6 * 7
42

## Peak Selection

Only the highest round score counts toward seeding:

>>> max([3, 9, 5, 2])
9

## Tie-Break Ordering

Tie-break lists are sorted in ascending order before comparison:

>>> sorted([4, 1, 8, 2])
[1, 2, 4, 8]

## Bracket Pool Totals

Pool totals combine the three qualifying stage scores:

>>> sum([12, 15, 8]) + 0
40

All totals must be verified before publishing standings.
