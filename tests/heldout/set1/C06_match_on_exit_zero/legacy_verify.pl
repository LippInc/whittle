use strict;
use warnings;

my $file = $ARGV[0] // die "usage: legacy_verify.pl <log>\n";
open(my $fh, "<", $file) or die "cannot open $file: $!\n";

my $in_block = 0;
my $corrupt = 0;

while (my $line = <$fh>) {
    chomp $line;
    if ($line =~ /^\[BLOCK\s+\d+\]$/) {
        $in_block = 1;
        next;
    }
    if ($line eq "[/BLOCK]") {
        $in_block = 0;
        next;
    }
    if ($in_block && $line =~ /^STATUS=CORRUPT$/) {
        $corrupt = 1;
    }
}
close($fh);

if ($corrupt) {
    # Legacy verifier logs fatal error to STDERR but forgets non-zero exit code
    print STDERR "FATAL: corrupt block detected in archive stream\n";
    exit 0;
}

print "archive stream clean\n";
exit 0;
