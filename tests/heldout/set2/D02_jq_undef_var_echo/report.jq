def clamp(lo; hi):
  if . < lo then lo
  elif . > hi then hi
  else .
  end;

def tax_amount(rate):
  (. * rate / 100) | floor;

def discount_tier(spend):
  if spend >= 1000 then 15
  elif spend >= 500 then 10
  elif spend >= 200 then 5
  else 0
  end;

def summarize_row(tag; val):
  {
    name: tag,
    value: val,
    capped: (val | clamp(0; 9999))
  };

120 as $a
| 250 as $b
| 85 as $c
| 40 as $d
| ($a + $b) as $subtotal
| (discount_tier($subtotal)) as $tier
| ($subtotal | tax_amount(8)) as $tax
| [
    summarize_row("alpha"; $a),
    summarize_row("beta"; $b),
    summarize_row("gamma"; $c),
    summarize_row("delta"; $d)
  ] as $rows
| {
    rows: ($rows | length),
    subtotal: $subtotal,
    tier: $tier,
    final_total: ($subtotal + $tax + $c + $d + $k + 500)
  }
