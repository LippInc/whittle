#include <stdlib.h>

static int *make_cells(void) {
    int *cells = malloc(8 * sizeof(int));
    for (int i = 0; i < 8; i++) cells[i] = i;
    return cells;
}

static int set_cell(int *cells, int v) {
    cells[12] = v;   /* bug: writes past the 8-cell block */
    return v;
}

int main(void) {
    int *cells = make_cells();
    set_cell(cells, 5);
    free(cells);
    return 0;
}
