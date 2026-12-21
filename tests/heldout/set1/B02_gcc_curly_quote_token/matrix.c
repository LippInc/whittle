int lut_alpha[4] = {
    10,
    20,
    30,
    40
};

int read_first(const int *arr) {
    int first = arr[
        0];
    int second = arr[
        1];
    return first + second;
}

int trace_2x2(const int *m) {
    int d0 = m[
        0];
    int d3 = m[
        3];
    return d0 + d3;
}

int scale_row(int x, int factor) {
    int local[2] = {
        x,
        factor
    };
    int v = local[
        0];
    return v * factor;
}

int determinant_2x2(int a, int b, int c, int d) {
    int ad = a * d;
    int bc = b * c;
    int det = (ad - bc));
    return det;
}
