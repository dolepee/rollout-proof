#include "live_protocol.h"
#include "process.h"
#include "trial.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

struct endpoint {
    pid_t pid;
    int channel;
};

struct job {
    struct endpoint writer;
    struct live_request request;
};

struct reply {
    int error;
    int id;
};

struct ledger {
    int rows;
    int seen[LIVE_MAX_RECORD + 1];
    int duplicates;
    int first_duplicate;
    int missing;
    int invalid;
    int first_format_2;
};

struct readback {
    int status;
    int rows;
    int unsupported;
};

static const char *binary_dir;
static char directory[PATH_MAX], database_path[PATH_MAX];
static struct endpoint writer;
static int writer_events = -1;
static int jobs = -1, replies = -1;
static pid_t client;
static int issued, acknowledged, reply_errors, lost_replies, observed_commits, retried_id;
static int forced_crashes;
static int committed_while_pending;
static int old_writer_rollback_ack;
static pid_t writer_before_gate;
static bool checkpoint_tested;
static bool gate_switched_in_place;
static long retry_us;

static bool open_pipe(int descriptors[2])
{
    if (pipe(descriptors) == -1) {
        return false;
    }
    if (fcntl(descriptors[0], F_SETFD, FD_CLOEXEC) == -1 ||
        fcntl(descriptors[1], F_SETFD, FD_CLOEXEC) == -1) {
        close(descriptors[0]);
        close(descriptors[1]);
        return false;
    }
    return true;
}

static bool start_writer(int version, int pause_id, bool deduplicate)
{
    char path[PATH_MAX];
    int events[2];
    if (!worker_path(path, sizeof(path), binary_dir, "live-writer", version) || !open_pipe(events)) {
        return false;
    }
    writer.pid = fork();
    if (writer.pid == 0) {
        char event_fd[24], paused[24];
        snprintf(event_fd, sizeof(event_fd), "%d", events[1]);
        snprintf(paused, sizeof(paused), "%d", pause_id);
        if (fcntl(events[1], F_SETFD, 0) == 0) {
            execl(path, path, database_path, event_fd, paused, deduplicate ? "dedup" : "append", (char *)NULL);
        }
        _exit(127);
    }
    close(events[1]);
    writer_events = events[0];
    return writer.pid > 0 && transfer_read(writer_events, &writer.channel, sizeof(writer.channel));
}

static bool stop_writer(void)
{
    if (writer_events >= 0) {
        close(writer_events);
        writer_events = -1;
    }
    if (writer.pid <= 0) {
        return false;
    }
    int status;
    pid_t waited;
    pid_t pid = writer.pid;
    bool signalled = kill(pid, SIGKILL) == 0;
    do {
        waited = waitpid(pid, &status, 0);
    } while (waited == -1 && errno == EINTR);
    writer.pid = 0;
    return signalled && waited == pid && WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL;
}

static void client_loop(int incoming, int outgoing)
{
    struct job job;
    while (transfer_read(incoming, &job, sizeof(job))) {
        int connection = ConnectAttach(0, job.writer.pid, job.writer.channel, _NTO_SIDE_CHANNEL, 0);
        struct reply reply = {.id = -1};
        if (connection == -1) {
            reply.error = errno;
        } else {
            if (MsgSend(connection, &job.request, sizeof(job.request), &reply.id, sizeof(reply.id)) == -1) {
                reply.error = errno;
            }
            ConnectDetach(connection);
        }
        if (!transfer_write(outgoing, &reply, sizeof(reply))) {
            _exit(EXIT_FAILURE);
        }
    }
    _exit(EXIT_SUCCESS);
}

static bool start_client(void)
{
    int input[2], output[2];
    if (!open_pipe(input)) {
        return false;
    }
    if (!open_pipe(output)) {
        close(input[0]);
        close(input[1]);
        return false;
    }
    client = fork();
    if (client == 0) {
        close(input[1]);
        close(output[0]);
        client_loop(input[0], output[1]);
    }
    close(input[0]);
    close(output[1]);
    jobs = input[1];
    replies = output[0];
    return client > 0;
}

static bool submit(enum live_operation operation, int id)
{
    struct job job = {writer, {operation, id}};
    return transfer_write(jobs, &job, sizeof(job));
}

static bool complete_request(enum live_operation operation, int id)
{
    struct reply reply;
    if (!submit(operation, id) || !transfer_read(replies, &reply, sizeof(reply))) {
        return false;
    }
    if (reply.error || reply.id != id) {
        ++reply_errors;
    } else if (operation == LIVE_APPEND) {
        ++acknowledged;
    }
    return true;
}

static bool next_request(void)
{
    return complete_request(LIVE_APPEND, ++issued);
}

static bool read_ledger(struct ledger *ledger)
{
    sqlite3 *database = NULL;
    sqlite3_stmt *rows = NULL;
    if (sqlite3_open_v2(database_path, &database, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK ||
        sqlite3_prepare_v2(database, "SELECT id, format, value, checksum FROM records ORDER BY id",
                           -1, &rows, NULL) != SQLITE_OK) {
        sqlite3_close(database);
        return false;
    }
    int step;
    while ((step = sqlite3_step(rows)) == SQLITE_ROW) {
        int id = sqlite3_column_int(rows, 0);
        int format = sqlite3_column_int(rows, 1);
        ++ledger->rows;
        if (id < 1 || id > issued || id > LIVE_MAX_RECORD) {
            ++ledger->invalid;
            continue;
        }
        if (++ledger->seen[id] > 1) {
            ++ledger->duplicates;
            if (!ledger->first_duplicate) {
                ledger->first_duplicate = id;
            }
        }
        if (format == 2 && !ledger->first_format_2) {
            ledger->first_format_2 = id;
        }
        if ((format != 1 && format != 2) || sqlite3_column_int(rows, 2) != id * 31 + 17 ||
            sqlite3_column_int(rows, 3) != (format == 2 ? id * 7 + 5 : 0)) {
            ++ledger->invalid;
        }
    }
    for (int id = 1; id <= issued; ++id) {
        ledger->missing += !ledger->seen[id];
    }
    sqlite3_finalize(rows);
    sqlite3_close(database);
    return step == SQLITE_DONE;
}

static bool probe_reader(int version, struct readback *reading)
{
    char path[PATH_MAX];
    if (!worker_path(path, sizeof(path), binary_dir, "live-reader", version)) {
        return false;
    }
    FILE *output = tmpfile();
    if (!output) {
        return false;
    }
    char *arguments[] = {path, database_path, NULL};
    reading->status = run_program(arguments, output, 3);
    rewind(output);
    char extra;
    bool captured = fscanf(output, "%d %d %c", &reading->rows, &reading->unsupported, &extra) == 2;
    fclose(output);
    return captured && (reading->status == EXIT_SUCCESS || reading->status == LIVE_UNSUPPORTED_FORMAT);
}

static bool retry_after_crash(int version, int next_pause, bool deduplicate)
{
    int pending = ++issued;
    int committed;
    struct ledger before = {0};
    struct reply reply;
    struct timespec started, finished;
    if (!submit(LIVE_APPEND, pending) || !transfer_read(writer_events, &committed, sizeof(committed)) ||
        committed != pending || !read_ledger(&before) ||
        clock_gettime(CLOCK_MONOTONIC, &started) == -1 || !stop_writer() ||
        !transfer_read(replies, &reply, sizeof(reply))) {
        return false;
    }
    committed_while_pending = before.seen[pending];
    ++forced_crashes;
    observed_commits += committed_while_pending == 1;
    // The writer never sent a reply after the commit hook. Its channel disappeared with the process.
    lost_replies += reply.error == ESRCH;
    reply_errors += reply.error != ESRCH;
    if (!start_writer(version, next_pause, deduplicate) || !complete_request(LIVE_APPEND, pending) ||
        clock_gettime(CLOCK_MONOTONIC, &finished) == -1) {
        return false;
    }
    retried_id = pending;
    retry_us = (finished.tv_sec - started.tv_sec) * 1000000L + (finished.tv_nsec - started.tv_nsec) / 1000;
    return true;
}

bool start_workload(const char *binaries, int version)
{
    if (version != 1) {
        return false;
    }
    binary_dir = binaries;
    const char *scratch = getenv("ROLLOUT_SCRATCH");
    char pattern[PATH_MAX];
    int length = snprintf(pattern, sizeof(pattern), "%s/rollout-live.XXXXXX", scratch ? scratch : "/tmp");
    if (length <= 0 || (size_t)length >= sizeof(pattern) || !mkdtemp(pattern)) {
        return false;
    }
    strcpy(directory, pattern);
    length = snprintf(database_path, sizeof(database_path), "%s/records.db", directory);
    return length > 0 && (size_t)length + sizeof("-journal") <= sizeof(database_path) &&
        start_client() && start_writer(1, 3, true) && next_request() && next_request();
}

bool replace_component(const char *name, int version)
{
    if (version != 2) {
        return false;
    }
    if (strcmp(name, "handoff") == 0 && issued == 2) {
        return retry_after_crash(2, 0, true) && next_request();
    }
    if (strcmp(name, "activate") == 0 && issued == 4) {
        if (!stop_writer() || !start_writer(1, 0, true)) {
            return false;
        }
        int prior_ack = acknowledged;
        if (!next_request() || !stop_writer() || !start_writer(2, 7, true)) {
            return false;
        }
        old_writer_rollback_ack = acknowledged > prior_ack ? issued : 0;
        checkpoint_tested = true;
        writer_before_gate = writer.pid;
        if (!complete_request(LIVE_ENABLE_FORMAT_2, 0) || !next_request()) {
            return false;
        }
        gate_switched_in_place = writer_before_gate == writer.pid;
        return true;
    }
    if (strcmp(name, "recover") == 0 && issued == 6) {
        return retry_after_crash(2, 0, !LIVE_BROKEN) && next_request();
    }
    return false;
}

bool observe_workload(unsigned step)
{
    struct ledger observed = {0};
    struct readback old = {0}, current = {0};
    if (!read_ledger(&observed) || !probe_reader(1, &old) || !probe_reader(2, &current)) {
        return false;
    }
    bool old_reader_agrees = observed.first_format_2
        ? old.status == LIVE_UNSUPPORTED_FORMAT && old.unsupported == observed.first_format_2 &&
            old.rows == observed.first_format_2 - 1
        : old.status == 0 && old.rows == observed.rows;
    observe(step, "unacknowledged_requests", issued - acknowledged);
    observe(step, "crash_observation_errors", observed_commits != forced_crashes || lost_replies != forced_crashes);
    observe(step, "reader_observation_errors",
            current.status != 0 || current.rows != observed.rows || !old_reader_agrees);
    observe(step, "checkpoint_errors", checkpoint_tested &&
            (!old_writer_rollback_ack || !gate_switched_in_place || !observed.first_format_2));
    observe(step, "records_expected", issued);
    observe(step, "records_committed", observed.rows);
    observe(step, "duplicate_records", observed.duplicates);
    observe(step, "first_duplicate", observed.first_duplicate);
    observe(step, "missing_records", observed.missing);
    observe(step, "payload_errors", observed.invalid);
    observe(step, "first_format_2", observed.first_format_2);
    observe(step, "v1_reader_exit", old.status);
    observe(step, "v1_reader_rows", old.rows);
    observe(step, "v1_reader_unsupported", old.unsupported);
    observe(step, "v2_reader_rows", current.rows);
    observe(step, "reply_errors", reply_errors);
    observe(step, "acknowledged", acknowledged);
    observe(step, "lost_replies", lost_replies);
    observe(step, "commits_before_reply", observed_commits);
    observe(step, "pending_record_copies", committed_while_pending);
    observe(step, "retried_id", retried_id);
    observe(step, "retry_us", retry_us);
    observe(step, "client_pid", client);
    observe(step, "writer_pid", writer.pid);
    observe(step, "writer_before_gate", writer_before_gate);
    observe(step, "v1_writer_rollback_ack", old_writer_rollback_ack);
    return true;
}

void stop_workload(void)
{
    stop_writer();
    if (jobs >= 0) {
        close(jobs);
    }
    if (replies >= 0) {
        close(replies);
    }
    if (client > 0) {
        wait_for_process(client);
    }
    if (directory[0]) {
        unlink(database_path);
        char journal[PATH_MAX + sizeof("-journal")];
        snprintf(journal, sizeof(journal), "%s-journal", database_path);
        unlink(journal);
        rmdir(directory);
    }
}
