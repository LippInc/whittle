struct GridCell {
    int row;
    int col;
    int weight;
};

static int clamp_int(int val, int lo, int hi) {
    if (val < lo) {
        return lo;
    }
    if (val > hi) {
        return hi;
    }
    return val;
}

static int dot_row(const int values[4], int scale) {
    int s0 = (values[0] + values[1]) * scale;
    int s1 = (values[2] + values[3]) * scale;
    return clamp_int(s0 + s1, 0, 10000);
}

int score_cell(struct GridCell cell, int bias) {
    int weights[4] = {2, 4, 6, 8};
    int row_term = (cell.row + 1) * weights[0];
    int col_term = (cell.col + 1) * weights[1];
    int base = dot_row(weights, cell.weight);
    int checksum = row_term + col_term + base + bias * 4];
    return checksum;
}

int total_border(int width, int height) {
    return (width * 2) + (height * 2);
}
