#include "trial.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void observe(unsigned step, const char *metric, long value)
{
    printf("%u %s %ld\n", step, metric, value);
}

bool worker_path(char *path, size_t capacity, const char *directory, const char *name, int version)
{
    int length = snprintf(path, capacity, "%s/%s-v%d", directory, name, version);
    return length > 0 && (size_t)length < capacity;
}

int main(int argc, char **argv)
{
    if (argc < 4 || (strcmp(argv[1], "upgrade") != 0 && strcmp(argv[1], "rollback") != 0)) {
        return EXIT_FAILURE;
    }
    char directory[PATH_MAX];
    const char *last_slash = strrchr(argv[0], '/');
    if (!last_slash || (size_t)(last_slash - argv[0]) >= sizeof(directory)) {
        return EXIT_FAILURE;
    }
    size_t length = (size_t)(last_slash - argv[0]);
    memcpy(directory, argv[0], length);
    directory[length] = '\0';

    int initial = strcmp(argv[1], "upgrade") == 0 ? 1 : 2;
    int target = 3 - initial;
    bool complete = start_workload(directory, initial) && observe_workload(0);
    for (int argument = 2; complete && argument < argc; ++argument) {
        complete = replace_component(argv[argument], target) && observe_workload((unsigned)(argument - 1));
    }
    stop_workload();
    if (!complete) {
        fputs("workload could not produce complete observations\n", stderr);
    }
    return complete ? EXIT_SUCCESS : EXIT_FAILURE;
}
