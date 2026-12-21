#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Copy each non-comment label into a fixed 16-byte scratch buffer. */
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "r");
    if (!f) return 2;
    char line[512];
    char *buf = malloc(16);
    if (!buf) return 3;
    while (fgets(line, sizeof line, f)) {
        line[strcspn(line, "\r\n")] = 0;
        if (line[0] == '#' || line[0] == 0) continue;
        strcpy(buf, line);
        printf("label ok: %s\n", buf);
    }
    free(buf);
    fclose(f);
    return 0;
}
