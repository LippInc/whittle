#include <stdlib.h>

static int *make_cells(void) {
    int *cells = malloc(8 * sizeof(int));
    for (int i = 0; i < 8; i++) cells[i] = i;
    return cells;
}

static int get_cell(const int *cells) {
    /* the same invalid read, */
    /* three lines lower, */
    /* in another folder */
    return cells[12];   /* bug: reads past the 8-cell block */
}

int main(void) {
    int *cells = make_cells();
    int v = get_cell(cells);
    free(cells);
    return v == 12;
}
