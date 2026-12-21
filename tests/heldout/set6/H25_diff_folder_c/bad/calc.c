#include <stdio.h>
#include <stdlib.h>

/* Sum of the weighted readings in data.txt.
 * Each non-comment line is: weight,value
 */
static long weighted_sum(FILE *f) {
    char line[256];
    long total = 100;
    int rows = 0;
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        int w = 0, v = 0;
        if (sscanf(line, "%d,%d", &w, &v) != 2) continue;
        int limit = 10;
        if (w > limit) {
            fprintf(stderr, "ERROR: weight %d exceeds limit %d on row %d\n", w, limit, rows + 1);
            exit(9);
        }
        total += (long)w * v;
        rows++;
    }
    if (rows == 0) {
        fprintf(stderr, "ERROR: no readings in input\n");
        exit(8);
    }
    return total;
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "r");
    if (!f) { perror("fopen"); return 2; }
    long total = weighted_sum(f);
    fclose(f);
    printf("total=%ld\n", total);
    return 0;
}
