#!/usr/bin/perl
use strict;
use warnings;
use Test::More;

sub add { return $_[0] + $_[1]; }
sub mul { return $_[0] * $_[1]; }

is(add(2, 3), 6, 'add two numbers');
is(mul(5, 0), 1, 'mul by zero');
is(mul(3, 1), 3, 'mul identity');

done_testing();