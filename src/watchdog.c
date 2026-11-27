#include "process.h"
#include "trial.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *binary_dir;
static int worker_version, watchdog_version;

bool start_workload(const char *directory, int version)
{
    binary_dir = directory;
    worker_version = watchdog_version = version;
    return true;
}

bool replace_component(const char *name, int version)
{
    if (strcmp(name, "worker") == 0) {
        worker_version = version;
        return true;
    }
    if (strcmp(name, "watchdog") == 0) {
        watchdog_version = version;
        return true;
    }
    return false;
}

bool observe_workload(unsigned step)
{
    char worker[PATH_MAX], watchdog[PATH_MAX], unit[16];
    if (!worker_path(worker, sizeof(worker), binary_dir, "heartbeat-worker", worker_version) ||
        !worker_path(watchdog, sizeof(watchdog), binary_dir, "heartbeat-watchdog", watchdog_version)) {
        return false;
    }
    snprintf(unit, sizeof(unit), "%u", step + 1);
    char path[] = "/tmp/rollout-watchdog.XXXXXX";
    int fd = mkstemp(path);
    if (fd == -1) {
        return false;
    }
    close(fd);
    FILE *capture = tmpfile();
    if (!capture) {
        unlink(path);
        return false;
    }
    char *arguments[] = {watchdog, worker, path, unit, NULL};
    int status = run_program(arguments, capture, 4);
    rewind(capture);
    unsigned acks, restarts, kills, pulses, ignored;
    char extra;
    bool complete = status == 0 &&
        fscanf(capture, "%u %u %u %u %u %c", &acks, &restarts, &kills, &pulses, &ignored, &extra) == 5;
    fclose(capture);

    unsigned processed = 0, invalid = 0, id;
    FILE *ledger = fopen(path, "r");
    unlink(path);
    if (!ledger) {
        return false;
    }
    while (fscanf(ledger, "%u", &id) == 1) {
        processed += id == step + 1;
        invalid += id != step + 1;
    }
    complete = complete && feof(ledger) && !ferror(ledger);
    fclose(ledger);
    if (!complete || pulses == 0) {
        return false;
    }
    observe(step, "units_processed", processed);
    observe(step, "missing_units", processed == 0);
    observe(step, "duplicate_units", processed > 1 ? processed - 1 : 0);
    observe(step, "unexpected_units", invalid);
    observe(step, "acks", acks);
    observe(step, "restarts", restarts);
    observe(step, "kills", kills);
    observe(step, "heartbeats", pulses);
    observe(step, "ignored_heartbeats", ignored);
    observe(step, "worker_version", worker_version);
    observe(step, "watchdog_version", watchdog_version);
    return true;
}

void stop_workload(void)
{
}
