#define _QNX_SOURCE 1
#include <stdio.h>
#include <string.h>
#include <sys/dispatch.h>
#include <time.h>

int main(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "time") == 0) {
        struct timespec now;
        if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
            return 1;
        printf("%lld\n", (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000);
        return 0;
    }

    const struct timespec pause = {.tv_nsec = 10000000};
    for (unsigned attempt = 0; attempt < 250; ++attempt) {
        int connection = name_open("sortmed", 0);
        if (connection != -1) {
            name_close(connection);
            return 0;
        }
        nanosleep(&pause, NULL);
    }
    fputs("sortmed did not register its QNX service name\n", stderr);
    return 1;
}
