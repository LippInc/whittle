use strict;
use warnings;
use lib '.';
use Money;
use Test::More;

# Exact dollar amounts
is(Money::fmt_cents(0), '$0.00', 'zero cents');
is(Money::fmt_cents(100), '$1.00', 'one dollar');
is(Money::fmt_cents(2500), '$25.00', 'twenty five dollars');

# Two-digit cents
is(Money::fmt_cents(125), '$1.25', 'one twenty five');
is(Money::fmt_cents(999), '$9.99', 'nine ninety nine');

# Single-digit cents (first failure here)
is(Money::fmt_cents(105), '$1.05', 'one oh five');

# Negative two-digit cents
is(Money::fmt_cents(-450), '-$4.50', 'negative four fifty');

# More single-digit cents failures
is(Money::fmt_cents(204), '$2.04', 'two oh four');
is(Money::fmt_cents(309), '$3.09', 'three oh nine');

done_testing();
