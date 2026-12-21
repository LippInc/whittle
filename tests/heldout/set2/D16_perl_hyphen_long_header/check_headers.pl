use strict;
use warnings;

my %VALID_HEADERS = map { $_ => 1 } (
    "x-request-trace-correlation-identifier",
    "x-upstream-connect-timeout-milliseconds",
    "x-response-payload-compression-threshold",
    "organization-billing-subscription-max-limit",
    "x-organization-billing-subscription-max-limit",
    "x-background-worker-concurrency-ceiling",
    "x-webhook-delivery-retry-window-seconds",
);

my $path = shift @ARGV;
if (!defined $path) {
    die "usage: perl check_headers.pl <headers.txt>\n";
}

open my $fh, "<", $path or die "cannot open $path: $!\n";
my $line_no = 0;
while (my $line = <$fh>) {
    $line_no++;
    $line =~ s/\r?\n$//;
    $line =~ s/^\s+//;
    $line =~ s/\s+$//;
    next if $line eq "" || $line =~ /^#/;

    if ($line !~ /^([a-z][a-z0-9-]*)\s*:\s*(-?[0-9]+)$/) {
        die "HeaderSyntaxError: malformed header line at line $line_no\n";
    }
    my ($hdr, $num) = ($1, $2 + 0);
    if (!$VALID_HEADERS{$hdr}) {
        die "UnknownHeaderError: unsupported header '$hdr'\n";
    }
    if ($num <= 0) {
        die "HeaderValueError: non-positive quota ($num) in header '$hdr'\n";
    }
}
close $fh;
