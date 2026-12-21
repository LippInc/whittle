#!/usr/bin/perl
use strict;
use warnings;

my $file = shift @ARGV or die "usage: $0 MODFILE\n";
open(my $fh, '<', $file) or die "cannot open $file: $!\n";
while (my $line = <$fh>) {
    chomp $line;
    next if $line =~ /^\s*(#|$)/;
    eval "require $line; 1" or die $@;
}
print "all modules loaded\n";
