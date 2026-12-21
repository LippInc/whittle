#include <stdio.h>
#include <stdlib.h>
#include <assert.h>

/* Validate a list of rectangles: width,height per line. */
static int check_width(int w) {
    assert(w > 0 && w <= 100);
    return w;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *f = fopen(argv[1], "r");
    assert(f != NULL);
    char line[256];
    int rows = 0;
    long area = 0;
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        int w = 0, h = 0;
        if (sscanf(line, "%d,%d", &w, &h) != 2) continue;
        rows++;
        check_width(w);
        area += (long)w * h;
    }
    assert(rows > 0);
    printf("rectangles=%d area=%ld\n", rows, area);
    fclose(f);
    return 0;
}
