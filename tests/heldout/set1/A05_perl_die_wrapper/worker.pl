use strict;
use warnings;

my $path = $ARGV[0] // die "missing input path";
open(my $fh, "<", $path) or die "cannot open $path: $!";

my $has_account = 0;
my $balance = 0;

while (my $line = <$fh>) {
    chomp $line;
    next if $line =~ /^\s*$/ || $line =~ /^\s*#/;

    if ($line =~ /^ACCOUNT\s+(\S+)$/) {
        $has_account = 1;
        $balance = 0;
        next;
    }

    if (!$has_account) {
        die "missing ACCOUNT header before transaction";
    }

    if ($line =~ /^CREDIT\s+(-?\d+)$/) {
        $balance += $1;
    } elsif ($line =~ /^DEBIT\s+(-?\d+)$/) {
        $balance -= $1;
    } elsif ($line =~ /^SPLIT\s+(-?\d+)$/) {
        my $parts = $1;
        my $share = int($balance / $parts);
        $balance = $share;
    } else {
        die "unrecognized ledger directive";
    }
}
close($fh);

if (!$has_account) {
    die "missing ACCOUNT header in empty feed";
}
exit 0;
