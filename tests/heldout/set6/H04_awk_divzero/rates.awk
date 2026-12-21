# rate report: price per unit per sku
BEGIN { FS = "," }
NR == 1 { next }
/^#/ { next }
{
    price = $2 + 0
    units = $3 + 0
    per = price / units
    printf "%s: %.2f per unit\n", $1, per
}
END { print "report done" }
