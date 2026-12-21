#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    FILE *f = fopen(argv[1], "r");
    if (!f) return 2;
    int table[8] = {0};
    char line[128];
    while (fgets(line, sizeof line, f)) {
        int idx = atoi(line);
        if (idx >= 0 && idx < 8) {
            table[idx] = idx * 2;
            printf("stored %d\n", idx);
            fflush(stdout);
        } else if (idx >= 100) {
            int *p = NULL;
            *p = idx; /* deliberate crash for large out-of-range indexes */
            table[idx % 8] = 1;
        } else if (idx != 0) {
            printf("ignored %d\n", idx);
            fflush(stdout);
        }
    }
    printf("done\n");
    return 0;
}
