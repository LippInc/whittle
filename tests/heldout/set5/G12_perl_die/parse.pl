#!/usr/bin/perl
use strict;
use warnings;

my $file = $ARGV[0];
open(my $fh, '<', $file) or die "cannot open $file: $!";
my $header = <$fh>;
my $total = 0;
my $count = 0;
while (my $line = <$fh>) {
    chomp $line;
    next if $line =~ /^\s*$/;
    my ($name, $score) = split /,/, $line, 2;
    if ($score !~ /^\d+$/) {
        die "bad score '$score' for $name at line $.\n";
    }
    $count += 1;
    $total += $score;
    print "item $count: $name=$score\n";
}
print "total $total over $count items\n";