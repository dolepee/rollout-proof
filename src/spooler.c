#include "process.h"
#include "spool_format.h"
#include "trial.h"
#ifdef EXPANDED_PIPELINE
#include "spool_pipeline.h"
#endif

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static char temporary_dir[] = "/tmp/rollout-spool.XXXXXX";
static char spool_path[sizeof(temporary_dir) + sizeof("/records.log")];
static char index_path[sizeof(temporary_dir) + sizeof("/records.idx")];
static const char *binary_dir;
static int writer_version;
static int reader_version;
static int indexer_version;
static int next_record;

bool start_workload(const char *directory, int version)
{
    binary_dir = directory;
    writer_version = version;
    reader_version = version;
    indexer_version = version;
    if (!mkdtemp(temporary_dir)) {
        return false;
    }
    snprintf(spool_path, sizeof(spool_path), "%s/records.log", temporary_dir);
    snprintf(index_path, sizeof(index_path), "%s/records.idx", temporary_dir);
#ifdef EXPANDED_PIPELINE
    start_pipeline(temporary_dir, version);
#endif
    return true;
}

bool replace_component(const char *name, int version)
{
    if (strcmp(name, "writer") == 0) {
        writer_version = version;
    } else if (strcmp(name, "reader") == 0) {
        reader_version = version;
    } else if (strcmp(name, "indexer") == 0) {
        indexer_version = version;
    } else {
#ifdef EXPANDED_PIPELINE
        return replace_stage(name, version);
#else
        return false;
#endif
    }
    return true;
}

static int invoke(char *const arguments[], FILE *output)
{
    pid_t child = fork();
    if (child < 0) {
        return -1;
    }
    if (child == 0) {
        if (output && dup2(fileno(output), STDOUT_FILENO) == -1) {
            _exit(126);
        }
        execv(arguments[0], arguments);
        _exit(127);
    }
    return wait_for_process(child);
}

struct retained {
    int stored;
    int format_2;
    int version[MAX_SPOOL_RECORDS + 1];
};

static bool read_retained(struct retained *retained)
{
    FILE *file = fopen(spool_path, "r");
    if (!file) {
        return false;
    }
    char line[64];
    bool valid = true;
    while (fgets(line, sizeof(line), file)) {
        int version, record;
        if (sscanf(line, "%d %d", &version, &record) != 2 || record < 1 || record > MAX_SPOOL_RECORDS ||
            (version != 1 && version != 2) || retained->version[record]) {
            valid = false;
            break;
        }
        retained->version[record] = version;
        ++retained->stored;
        retained->format_2 += version == 2;
    }
    valid = valid && !ferror(file);
    fclose(file);
    return valid;
}

struct reads {
    int seen[MAX_SPOOL_RECORDS + 1];
    int unsupported_record;
    int unsupported_format;
};

static bool read_worker_output(FILE *output, struct reads *reads)
{
    rewind(output);
    char line[64];
    while (fgets(line, sizeof(line), output)) {
        char event[16], extra;
        int record, version;
        int fields = sscanf(line, "%15s %d %d %c", event, &record, &version, &extra);
        if (fields < 2 || record < 1 || record > MAX_SPOOL_RECORDS) {
            return false;
        }
        if (strcmp(event, "record") == 0 && fields == 2) {
            ++reads->seen[record];
        } else if (strcmp(event, "unsupported") == 0 && fields == 3 && !reads->unsupported_record) {
            reads->unsupported_record = record;
            reads->unsupported_format = version;
        } else {
            return false;
        }
    }
    return !ferror(output);
}

static bool capture_reads(char *const args[], int version, const struct retained *retained,
                          struct reads *reads, int *status)
{
    FILE *output = tmpfile();
    if (!output) {
        return false;
    }
    *status = invoke(args, output);
    bool complete = read_worker_output(output, reads);
    fclose(output);
    if (!complete) {
        return false;
    }
    if (*status == READER_UNSUPPORTED_FORMAT) {
        return reads->unsupported_record &&
            retained->version[reads->unsupported_record] == reads->unsupported_format &&
            reads->unsupported_format > version;
    }
    return *status == 0 && !reads->unsupported_record;
}

static bool observe_index(struct reads *entries, const struct retained *retained, int *invalid)
{
    FILE *index = fopen(index_path, "r");
    FILE *log = fopen(spool_path, "r");
    if (!index || !log) {
        if (index) {
            fclose(index);
        }
        if (log) {
            fclose(log);
        }
        return false;
    }
    char line[64], record_line[64];
    while (fgets(line, sizeof(line), index)) {
        int id, version, actual_id;
        long offset;
        char extra;
        if (sscanf(line, "%d %ld %c", &id, &offset, &extra) != 2 || id < 1 || id > MAX_SPOOL_RECORDS ||
            offset < 0 || fseek(log, offset, SEEK_SET) != 0 || !fgets(record_line, sizeof(record_line), log) ||
            sscanf(record_line, "%d %d", &version, &actual_id) != 2 ||
            actual_id != id || retained->version[id] != version) {
            ++*invalid;
            continue;
        }
        ++entries->seen[id];
        *invalid += entries->seen[id] > 1;
    }
    bool complete = !ferror(log) && !ferror(index);
    fclose(log);
    fclose(index);
    return complete;
}

bool observe_workload(unsigned step)
{
    char writer[PATH_MAX], reader[PATH_MAX], indexer[PATH_MAX], id[16];
    if (!worker_path(writer, sizeof(writer), binary_dir, "spool-writer", writer_version) ||
        !worker_path(reader, sizeof(reader), binary_dir, "spool-reader", reader_version) ||
        !worker_path(indexer, sizeof(indexer), binary_dir, "spool-indexer", indexer_version)) {
        return false;
    }
    ++next_record;
    snprintf(id, sizeof(id), "%d", next_record);
    char *write_record[] = {writer, spool_path, id, NULL};
    if (invoke(write_record, NULL) != 0) {
        return false;
    }
    struct retained retained = {0};
    if (!read_retained(&retained) || retained.stored != next_record ||
        retained.version[next_record] != writer_version) {
        return false;
    }

    char *read_records[] = {reader, spool_path, NULL};
    char *index_records[] = {indexer, spool_path, index_path, NULL};
    struct reads reads = {0}, entries = {0};
    int reader_exit, index_exit, invalid_index_entries = 0;
    if (!capture_reads(read_records, reader_version, &retained, &reads, &reader_exit) ||
        !capture_reads(index_records, indexer_version, &retained, &entries, &index_exit) ||
        !observe_index(&entries, &retained, &invalid_index_entries)) {
        return false;
    }

    int missing = 0, duplicates = 0, unexpected = 0, missing_entries = 0;
    for (int record = 1; record <= MAX_SPOOL_RECORDS; ++record) {
        missing += record <= next_record && reads.seen[record] == 0;
        duplicates += reads.seen[record] > 1;
        unexpected += record > next_record && reads.seen[record] > 0;
        missing_entries += record <= next_record && entries.seen[record] == 0;
    }
    observe(step, "current_record_reads", reads.seen[next_record]);
    observe(step, "missing_records", missing);
    observe(step, "duplicate_records", duplicates);
    observe(step, "unexpected_records", unexpected);
    observe(step, "reader_exit", reader_exit);
    observe(step, "reader_version", reader_version);
    observe(step, "writer_version", writer_version);
    observe(step, "stored_records", retained.stored);
    observe(step, "stored_format_2_records", retained.format_2);
    observe(step, "prior_format_2_records", retained.format_2 - (writer_version == 2));
    observe(step, "unsupported_record", reads.unsupported_record);
    observe(step, "unsupported_format", reads.unsupported_format);
    observe(step, "indexer_version", indexer_version);
    observe(step, "current_record_indexed", entries.seen[next_record]);
    observe(step, "missing_index_entries", missing_entries);
    observe(step, "invalid_index_entries", invalid_index_entries);
    observe(step, "index_exit", index_exit);
    observe(step, "index_unsupported_record", entries.unsupported_record);
    observe(step, "index_unsupported_format", entries.unsupported_format);
#ifdef EXPANDED_PIPELINE
    return observe_pipeline(binary_dir, spool_path, step);
#else
    return true;
#endif
}

void stop_workload(void)
{
    if (spool_path[0]) {
#ifdef EXPANDED_PIPELINE
        stop_pipeline();
#endif
        unlink(spool_path);
        unlink(index_path);
        rmdir(temporary_dir);
    }
}
