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
    int base = 400;
    int per_kg = weight_kg * 35;
    int zone_extra = zone * 20;
    return base + per_kg + zone_extra;
}

int apply_coupon(int amount, int discount_cents) {
    int reduced = amount - discount_cents;
    return clamp_value(reduced, 0, 1000000);
}

int compute_total(int qty, int price) {
    int subtotal = qty * price;
    int shipping = compute_shipping(qty, 2);
    return subtotal + shipping;
}

int preview_cart() {
    int first = compute_total(4, 250);
    int after_coupon = apply_coupon(first, 100);
    return after_coupon;
}
