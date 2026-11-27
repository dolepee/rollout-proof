#include "live_protocol.h"
#include "process.h"

#include <sqlite3.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <unistd.h>

static bool record_request(sqlite3 *database, int id, bool deduplicate)
{
    const char *sql = deduplicate
        ? "INSERT INTO records SELECT ?1, format, ?1*31+17, CASE format WHEN 2 THEN ?1*7+5 ELSE 0 END"
          " FROM mode WHERE NOT EXISTS (SELECT 1 FROM records WHERE id=?1)"
        : "INSERT INTO records SELECT ?1, format, ?1*31+17, CASE format WHEN 2 THEN ?1*7+5 ELSE 0 END"
          " FROM mode";
    sqlite3_stmt *statement = NULL;
    bool written = sqlite3_prepare_v2(database, sql, -1, &statement, NULL) == SQLITE_OK &&
        sqlite3_bind_int(statement, 1, id) == SQLITE_OK && sqlite3_step(statement) == SQLITE_DONE;
    sqlite3_finalize(statement);
    return written;
}

int main(int argc, char **argv)
{
    if (argc != 5) {
        return EXIT_FAILURE;
    }
    bool deduplicate = strcmp(argv[4], "dedup") == 0;
    sqlite3 *database = NULL;
    const char *initialize =
        "PRAGMA synchronous=FULL;"
        "CREATE TABLE IF NOT EXISTS records (id INTEGER, format INTEGER, value INTEGER, checksum INTEGER);"
        "CREATE TABLE IF NOT EXISTS mode (format INTEGER);"
        "INSERT INTO mode SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM mode);";
    if (sqlite3_open(argv[1], &database) != SQLITE_OK ||
        sqlite3_exec(database, initialize, NULL, NULL, NULL) != SQLITE_OK) {
        fprintf(stderr, "open live spool: %s\n", sqlite3_errmsg(database));
        sqlite3_close(database);
        return EXIT_FAILURE;
    }
    int signal_fd = atoi(argv[2]);
    int pause_id = atoi(argv[3]);
    int channel = ChannelCreate(0);
    if (channel == -1 || !transfer_write(signal_fd, &channel, sizeof(channel))) {
        sqlite3_close(database);
        return EXIT_FAILURE;
    }
    for (;;) {
        struct live_request request;
        int rcvid = MsgReceive(channel, &request, sizeof(request), NULL);
        if (rcvid < 0) {
            break;
        }
        if (rcvid == 0) {
            continue;
        }
        bool written;
        if (request.operation == LIVE_ENABLE_FORMAT_2) {
            written = WRITER_VERSION == 2 &&
                sqlite3_exec(database, "UPDATE mode SET format=2", NULL, NULL, NULL) == SQLITE_OK;
        } else {
            written = request.operation == LIVE_APPEND && request.id > 0 && request.id <= LIVE_MAX_RECORD &&
                record_request(database, request.id, deduplicate);
        }
        if (written && request.operation == LIVE_APPEND && request.id == pause_id) {
            // The autocommit transaction has finished. The test supervisor can now kill this writer
            // while the client is still reply-blocked on this exact request ID.
            if (!transfer_write(signal_fd, &request.id, sizeof(request.id))) {
                break;
            }
            for (;;) {
                pause();
            }
        }
        int reply = written ? request.id : -1;
        MsgReply(rcvid, 0, &reply, sizeof(reply));
    }
    sqlite3_close(database);
    return EXIT_FAILURE;
}
