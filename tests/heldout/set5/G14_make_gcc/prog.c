#include <stdio.h>

int main(void) {
    int total = undeclared_count;
    int total = 3;
    printf("total %d\n", total);
    return 0;
}