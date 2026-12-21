use strict;
use warnings;

my %ALLOWED_KEYS = map { $_ => 1 } (
    "global_api_rate_limit",
    "worker_thread_pool_size",
    "session_idle_expiry_seconds",
    "webhook_retry_backoff_seconds",
    "audit_log_retention_window_days",
    "database_connection_pool_max_limit",
    "organization_billing_subscription_max_limit",
    "per_organization_billing_subscription_max_limit",
    "background_job_queue_concurrency_limit",
    "attachment_upload_payload_bytes_limit",
);

my $path = shift @ARGV;
if (!defined $path) {
    die "usage: perl check_limits.pl <file.ini>\n";
}

open my $fh, "<", $path or die "cannot open $path: $!\n";
my $line_no = 0;
while (my $line = <$fh>) {
    $line_no++;
    $line =~ s/\r?\n$//;
    $line =~ s/^\s+//;
    $line =~ s/\s+$//;
    next if $line eq "" || $line =~ /^[#;]/;
    next if $line =~ /^\[[A-Za-z0-9_.-]+\]$/;

    if ($line !~ /^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?[0-9]+)$/) {
        die "SyntaxError: malformed setting at line $line_no\n";
    }
    my ($key, $val) = ($1, $2 + 0);
    if (!$ALLOWED_KEYS{$key}) {
        die "UnknownKeyError: unrecognized setting \"$key\"\n";
    }
    if ($val < 0) {
        die "LimitRangeError: negative limit ($val) for key \"$key\"\n";
    }
}
close $fh;
