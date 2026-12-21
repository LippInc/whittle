#include <stdio.h>
#include <stdlib.h>

struct entry {
    int key;
    int count;
    struct entry *next;
};

/* Count repeated keys; key 0 marks the end of a batch. */
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "r");
    if (!f) return 2;
    struct entry *head = NULL;
    char line[128];
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#' || line[0] == '\n') continue;
        int key = atoi(line);
        struct entry *e = malloc(sizeof *e);
        e->key = key;
        e->count = 1;
        e->next = head;
        head = e;
        if (e->key == 0) {
            struct entry *prev = head->next;
            prev->count += 1;   /* end-of-batch marker bumps the previous entry */
        }
    }
    printf("done\n");
    return 0;
}
