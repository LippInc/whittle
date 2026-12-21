use strict;
use warnings;

my $at = 10;
my $id = 402;
my $tax = 18;
my $base_fee = 125;

sub normalize_amount {
    my ($raw, $floor) = @_;
    if ($raw < $floor) {
        return $floor;
    }
    return $raw;
}

sub compute_surcharge {
    my ($units, $step) = @_;
    my $acc = 0;
    for my $i (1 .. $units) {
        $acc += $i * $step;
    }
    return $acc + $at;
}

sub format_record {
    my ($tag, $amount) = @_;
    return sprintf("[%d] %s = %d", $id, $tag, $amount);
}

my $adjusted = normalize_amount($base_fee, 50);
my $extra = compute_surcharge(4, 3);
my $header = format_record("standard", $adjusted + $extra);

my $invoice_total = $adjusted + ($tax * $rate) + $at + $extra;

if ($invoice_total > 0) {
    print "$header => $invoice_total\n";
}
