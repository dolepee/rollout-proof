#include "live_protocol.h"

#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv)
{
    if (argc != 2) {
        return EXIT_FAILURE;
    }
    sqlite3 *database = NULL;
    sqlite3_stmt *rows = NULL;
    if (sqlite3_open_v2(argv[1], &database, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK ||
        sqlite3_prepare_v2(database, "SELECT id, format FROM records ORDER BY id", -1, &rows, NULL) != SQLITE_OK) {
        sqlite3_close(database);
        return EXIT_FAILURE;
    }
    int count = 0;
    int unsupported = 0;
    int step;
    while ((step = sqlite3_step(rows)) == SQLITE_ROW) {
        if (sqlite3_column_int(rows, 1) > READER_VERSION) {
            unsupported = sqlite3_column_int(rows, 0);
            break;
        }
        ++count;
    }
    sqlite3_finalize(rows);
    sqlite3_close(database);
    if (step != SQLITE_DONE && !unsupported) {
        return EXIT_FAILURE;
    }
    printf("%d %d\n", count, unsupported);
    return unsupported ? LIVE_UNSUPPORTED_FORMAT : EXIT_SUCCESS;
}
