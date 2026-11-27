#include "spool_format.h"

#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

#if defined(WRITER_VERSION)

int main(int argc, char **argv)
{
    if (argc != 3) {
        return EXIT_FAILURE;
    }
    char *end;
    long record = strtol(argv[2], &end, 10);
    if (*end || record < 1 || record > MAX_SPOOL_RECORDS) {
        return EXIT_FAILURE;
    }
    FILE *log = fopen(argv[1], "a");
    if (!log) {
        perror("open spool for append");
        return EXIT_FAILURE;
    }
    int written = WRITER_VERSION == 1
        ? fprintf(log, "1 %ld\n", record)
        : fprintf(log, "2 %ld %ld\n", record, record * 31 + 17);
    int closed = fclose(log);
    return written > 0 && closed == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}

#else

#if defined(INDEXER_VERSION)
#define SUPPORTED_FORMAT INDEXER_VERSION
#else
#define SUPPORTED_FORMAT READER_VERSION
#endif

int main(int argc, char **argv)
{
    const bool write_index =
#if defined(INDEXER_VERSION)
        true;
#else
        false;
#endif
    if (argc != (write_index ? 3 : 2)) {
        return EXIT_FAILURE;
    }
    FILE *log = fopen(argv[1], "r");
    if (!log) {
        perror("open spool for reading");
        return EXIT_FAILURE;
    }
    FILE *index = write_index ? fopen(argv[2], "w") : NULL;
    if (write_index && !index) {
        fclose(log);
        perror("open record index");
        return EXIT_FAILURE;
    }
    char line[64];
    int status = EXIT_SUCCESS;
    for (;;) {
        long offset = ftell(log);
        if (!fgets(line, sizeof(line), log)) {
            break;
        }
        int version;
        long record, checksum;
        char extra;
        int fields = sscanf(line, "%d %ld %ld %c", &version, &record, &checksum, &extra);
        if (fields < 2 || record < 1 || record > MAX_SPOOL_RECORDS ||
            !((version == 1 && fields == 2) ||
              (version == 2 && fields == 3 && checksum == record * 31 + 17))) {
            status = EXIT_FAILURE;
            break;
        }
        if (version > SUPPORTED_FORMAT) {
            printf("unsupported %ld %d\n", record, version);
            status = READER_UNSUPPORTED_FORMAT;
            break;
        }
        if (write_index) {
            if (offset < 0 || fprintf(index, "%ld %ld\n", record, offset) < 0) {
                status = EXIT_FAILURE;
                break;
            }
        } else {
            printf("record %ld\n", record);
        }
    }
    if (ferror(log) || fflush(stdout) == EOF) {
        status = EXIT_FAILURE;
    }
    if (index && fclose(index) == EOF) {
        status = EXIT_FAILURE;
    }
    fclose(log);
    return status;
}

#endif
