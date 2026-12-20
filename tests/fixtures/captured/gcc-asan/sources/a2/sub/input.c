#include <stdlib.h>

int main(void) {
    int *buf = malloc(4 * sizeof(int));
    for (int i = 0; i < 4; i++) buf[i] = i;
    /* the same overflow, */
    /* three lines lower, */
    /* in another folder */
    buf[6] = 42;   /* bug: writes past the 16-byte block */
    free(buf);
    return 0;
}
