int clamp_value(int v, int lo, int hi) {
    if (v < lo) {
        return lo;
    }
    if (v > hi) {
        return hi;
    }
    return v;
}

int compute_shipping(int weight_kg, int zone) {
    int base = 450;
    int per_kg = weight_kg * 40;
    int zone_extra = zone * 25;
    return base + per_kg + zone_extra;
}

int apply_coupon(int amount, int discount_cents) {
    int reduced = amount - discount_cents;
    return clamp_value(reduced, 0, 2000000);
}

int compute_total(int qty, int price, int tax_bps) {
    int subtotal = qty * price;
    int tax = (subtotal * tax_bps) / 10000;
    int fee = undeclared_tariff * qty;
    int shipping = compute_shipping(qty, 2);
    return subtotal + tax + shipping;
}

int preview_cart() {
    int first = compute_total(4, 250, 700);
    int after_coupon = apply_coupon(first, 150);
    return after_coupon;
}
