#include "spool_pipeline.h"
#include "process.h"
#include "spool_format.h"
#include "trial.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum artifact { ARCHIVE, RESTORE, EXPORT, INGEST, AUDIT };
static const char *const names[] = {"archive", "restore", "export", "ingest", "audit"};
static int versions[5];
static char paths[4][PATH_MAX];

void start_pipeline(const char *directory, int version)
{
    for (unsigned stage = ARCHIVE; stage <= AUDIT; ++stage) {
        versions[stage] = version;
        if (stage != AUDIT) {
            snprintf(paths[stage], sizeof(paths[stage]), "%s/%s", directory, names[stage]);
        }
    }
}

bool replace_stage(const char *name, int version)
{
    for (unsigned stage = ARCHIVE; stage <= AUDIT; ++stage) {
        if (strcmp(name, names[stage]) == 0) {
            versions[stage] = version;
            return true;
        }
    }
    return false;
}

static int run_stage(const char *binaries, enum artifact stage, char *input, char *output, char *import)
{
    char path[PATH_MAX];
    if (!worker_path(path, sizeof(path), binaries, "spool-stage", versions[stage])) {
        return -1;
    }
    char *argv[] = {path, (char *)names[stage], input, output, import, NULL};
    // The checker bounds the whole adapter trial, including these children.
    return run_child(argv, NULL);
}

static bool files_match(const char *source, const char *copy)
{
    FILE *original = fopen(source, "rb");
    FILE *restored = fopen(copy, "rb");
    bool equal = original && restored;
    int byte;
    while (equal && (byte = fgetc(original)) != EOF) {
        equal = byte == fgetc(restored);
    }
    equal = equal && fgetc(restored) == EOF && !ferror(original) && !ferror(restored);
    if (original) fclose(original);
    if (restored) fclose(restored);
    return equal;
}

bool observe_pipeline(const char *binaries, char *spool, unsigned step)
{
    int archive = run_stage(binaries, ARCHIVE, spool, paths[ARCHIVE], NULL);
    int export = run_stage(binaries, EXPORT, spool, paths[EXPORT], NULL);
    if (archive || export) {
        return false;
    }
    int restore = run_stage(binaries, RESTORE, paths[ARCHIVE], paths[RESTORE], NULL);
    int ingest = run_stage(binaries, INGEST, paths[EXPORT], paths[INGEST], NULL);
    if ((restore && restore != READER_UNSUPPORTED_FORMAT) || (ingest && ingest != READER_UNSUPPORTED_FORMAT)) {
        return false;
    }
    bool archive_matches = files_match(spool, paths[RESTORE]);
    bool export_matches = files_match(spool, paths[INGEST]);
    int audit = restore || ingest ? 4 : run_stage(binaries, AUDIT, spool, paths[RESTORE], paths[INGEST]);
    if (audit != 0 && audit != EXIT_FAILURE && audit != 4) {
        return false;
    }
    observe(step, "pipeline_errors", (!archive_matches || restore) + (!export_matches || ingest) +
            (audit == EXIT_FAILURE));
    observe(step, "archive_matches", archive_matches);
    observe(step, "export_matches", export_matches);
    observe(step, "restore_exit", restore);
    observe(step, "ingest_exit", ingest);
    observe(step, "audit_exit", audit);
    return true;
}

void stop_pipeline(void)
{
    for (unsigned stage = ARCHIVE; stage < AUDIT; ++stage) {
        if (paths[stage][0]) {
            unlink(paths[stage]);
        }
    }
}
