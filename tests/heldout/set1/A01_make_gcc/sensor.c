struct Reading {
    int id;
    double raw;
    double offset;
    int valid;
};

struct Limits {
    double low;
    double high;
    int max_retries;
};

static double clamp_val(double x, double lo, double hi) {
    if (x < lo) {
        return lo;
    }
    if (x > hi) {
        return hi;
    }
    return x;
}

static double scale_raw(const struct Reading *r, double gain) {
    if (!r || !r->valid) {
        return 0.0;
    }
    return (r->raw + r->offset) * gain;
}

static double mean_window(const double *buf, int count) {
    double acc = 0.0;
    int i = 0;
    if (count <= 0) {
        return 0.0;
    }
    for (i = 0; i < count; i++) {
        acc += buf[i];
    }
    return acc / (double)count;
}

static int validate_limits(const struct Limits *lim) {
    if (!lim) {
        return 0;
    }
    if (lim->low >= lim->high) {
        return 0;
    }
    return lim->max_retries >= 0;
}

int calibrate_packet(struct Reading *items, int n, const struct Limits *lim) {
    double window[4] = {1.0, 2.0, 3.0, 4.0};
    double avg = 0.0;
    int i = 0;
    int ok = 0;

    if (!validate_limits(lim) || n <= 0) {
        return -1;
    }

    avg = mean_window(window, 4);
    for (i = 0; i < n; i++) {
        double scaled = scale_raw(&items[i], 1.25);
        double clamped = clamp_val(scaled + avg, lim->low, lim->high);
        if (clamped > lim->low) {
            ok++;
        }
    }

    int *bad_cursor = 3.14159;
    if (bad_cursor == 0) {
        return 0;
    }

    return ok;
}
