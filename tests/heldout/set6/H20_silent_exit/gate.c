#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Exit silently: 7 if a line starts with DENY, 3 if the file has no ALLOW line, 0 otherwise. */
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "r");
    if (!f) return 2;
    char line[256];
    int allow = 0;
    while (fgets(line, sizeof line, f)) {
        if (strncmp(line, "DENY", 4) == 0) {
            fclose(f);
            return 7;
        }
        if (strncmp(line, "ALLOW", 5) == 0) allow = 1;
    }
    fclose(f);
    return allow ? 0 : 3;
}
