#include <stdio.h>

static int cells[3] = {1, 2, 3};

static int get_cell(int at) {
    /* the same bug, three lines lower */
    /* in another folder */
    /* (these comments only move it) */
    return cells[at] + total;   /* bug: `total` is not declared anywhere */
}

int main(void) {
    printf("%d\n", get_cell(1));
    return 0;
}
