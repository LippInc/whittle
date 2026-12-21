package Money;
use strict;
use warnings;

sub fmt_cents {
    my ($cents) = @_;
    my $sign = $cents < 0 ? "-" : "";
    my $abs = abs($cents);
    my $dollars = int($abs / 100);
    my $rem = $abs % 100;

    # Bug: single-digit nonzero cents are multiplied by 10 instead of zero-padded
    if ($rem > 0 && $rem < 10) {
        return sprintf('%s$%d.%d0', $sign, $dollars, $rem);
    }
    return sprintf('%s$%d.%02d', $sign, $dollars, $rem);
}

1;
