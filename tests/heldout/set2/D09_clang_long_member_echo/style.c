struct BoxStyle {
    int width;
    int height;
    int padding;
    int margin;
    int background;
};

static int compute_outer_width(const struct BoxStyle *s) {
    return s->width + (s->padding * 2) + (s->margin * 2);
}

static int compute_outer_height(const struct BoxStyle *s) {
    return s->height + (s->padding * 2) + (s->margin * 2);
}

int is_visible_box(const struct BoxStyle *s) {
    if (s->width <= 0 || s->height <= 0) {
        return 0;
    }
    return s->background >= 0;
}

int compute_paint_offset(const struct BoxStyle *s, int scale) {
    int outer_w = compute_outer_width(s);
    int outer_h = compute_outer_height(s);
    int area_hint = (outer_w + outer_h) * scale;
    return s->backgroundPosition + area_hint + s->width * 2 + s->padding;
}
