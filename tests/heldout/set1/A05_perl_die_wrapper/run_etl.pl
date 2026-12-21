use strict;
use warnings;

my $input = $ARGV[0];
if (!defined $input) {
    print STDERR "usage: run_etl.pl <feed>\n";
    exit 2;
}

my $rc = system($^X, "worker.pl", $input);
if ($rc != 0) {
    my $code = ($rc >> 8) || 1;
    print STDERR "etl-runner: ERROR: stage 'settle' exited with status $code\n";
    exit 1;
}
exit 0;
