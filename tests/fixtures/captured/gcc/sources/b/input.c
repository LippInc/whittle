#include <stdio.h>

static int cells[3] = {1, 2, 3};

static int get_cell(int at) {
    return cells[at] + item_count;   /* bug: `item_count` is not declared anywhere */
}

int main(void) {
    printf("%d\n", get_cell(1));
    return 0;
}
