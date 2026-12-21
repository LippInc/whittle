#include <stdio.h>
extern int missing_one(int);
extern int missing_two(int);

int main(void) {
    int a = missing_one(2);
    printf("%d\n", a);
    return missing_two(a);
}
