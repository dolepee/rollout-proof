#include "parcel_protocol.h"
#include "process.h"
#include "trial.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <unistd.h>

struct endpoint {
    pid_t pid;
    int channel;
};

struct job {
    struct endpoint router;
    int parcel;
};

static const char *binary_dir;
static int lane_pipe[2] = {-1, -1};
static int jobs = -1;
static int results = -1;
static pid_t scanner;
static struct endpoint router;
static int scanner_version;
static int router_version;

static bool start_router(int version)
{
    char binary[PATH_MAX];
    int readiness[2];
    if (!worker_path(binary, sizeof(binary), binary_dir, "parcel-router", version) || pipe(readiness) != 0) {
        return false;
    }
    router.pid = fork();
    if (router.pid == 0) {
        close(readiness[0]);
        char ready[16], lane[16];
        snprintf(ready, sizeof(ready), "%d", readiness[1]);
        snprintf(lane, sizeof(lane), "%d", lane_pipe[1]);
        execl(binary, binary, ready, lane, (char *)NULL);
        _exit(127);
    }
    close(readiness[1]);
    bool started = router.pid > 0 && transfer_read(readiness[0], &router.channel, sizeof(router.channel));
    close(readiness[0]);
    router_version = version;
    return started;
}

static void scanner_loop(int incoming, int outgoing, int version)
{
    close(lane_pipe[0]);
    close(lane_pipe[1]);
    struct job job;
    while (transfer_read(incoming, &job, sizeof(job))) {
        int connection = ConnectAttach(0, job.router.pid, job.router.channel, _NTO_SIDE_CHANNEL, 0);
        if (connection == -1) {
            _exit(EXIT_FAILURE);
        }
        int wire_version = 1;
        if (version == 2) {
            struct parcel_request capability = {.operation = CAPABILITIES};
            if (MsgSend(connection, &capability, sizeof(capability), &wire_version, sizeof(wire_version)) == -1) {
                _exit(EXIT_FAILURE);
            }
        }
        struct parcel_request request = {wire_version, job.parcel, DISPATCH};
        int error = MsgSend(connection, &request, sizeof(request), NULL, 0) == -1 ? errno : 0;
        ConnectDetach(connection);
        if (!transfer_write(outgoing, &error, sizeof(error))) {
            _exit(EXIT_FAILURE);
        }
    }
    _exit(EXIT_SUCCESS);
}

static bool start_scanner(int version)
{
    int to_scanner[2], from_scanner[2];
    if (pipe(to_scanner) == -1) {
        return false;
    }
    if (pipe(from_scanner) == -1) {
        close(to_scanner[0]);
        close(to_scanner[1]);
        return false;
    }
    scanner = fork();
    if (scanner == 0) {
        close(to_scanner[1]);
        close(from_scanner[0]);
        scanner_loop(to_scanner[0], from_scanner[1], version);
    }
    close(to_scanner[0]);
    close(from_scanner[1]);
    jobs = to_scanner[1];
    results = from_scanner[0];
    scanner_version = version;
    return scanner > 0 && fcntl(jobs, F_SETFD, FD_CLOEXEC) == 0 && fcntl(results, F_SETFD, FD_CLOEXEC) == 0;
}

static void stop_scanner(void)
{
    if (jobs != -1) {
        close(jobs);
        close(results);
        jobs = -1;
        results = -1;
    }
    if (scanner > 0) {
        wait_for_process(scanner);
        scanner = 0;
    }
}

static void stop_router(void)
{
    if (router.pid > 0) {
        kill(router.pid, SIGTERM);
        wait_for_process(router.pid);
        router.pid = 0;
    }
}

bool start_workload(const char *directory, int version)
{
    binary_dir = directory;
    if (pipe(lane_pipe) == -1 || fcntl(lane_pipe[0], F_SETFL, O_NONBLOCK) == -1 ||
        fcntl(lane_pipe[0], F_SETFD, FD_CLOEXEC) == -1) {
        return false;
    }
    return start_scanner(version) && start_router(version);
}

bool replace_component(const char *name, int version)
{
    if (strcmp(name, "router") == 0) {
        stop_router();
        return start_router(version);
    }
    if (strcmp(name, "scanner") == 0) {
        stop_scanner();
        return start_scanner(version);
    }
    return false;
}

bool observe_workload(unsigned step)
{
    struct job job = {router, (int)step + 1};
    int scanner_error;
    if (!transfer_write(jobs, &job, sizeof(job)) || !transfer_read(results, &scanner_error, sizeof(scanner_error))) {
        return false;
    }
    int routes = 0, matches = 0;
    struct lane_event event;
    ssize_t length;
    while ((length = read(lane_pipe[0], &event, sizeof(event))) == (ssize_t)sizeof(event)) {
        ++routes;
        matches += event.parcel == job.parcel && event.lane == DISPATCH_LANE;
    }
    if (length != -1 || errno != EAGAIN) {
        return false;
    }
    observe(step, "routes_observed", routes);
    observe(step, "matching_routes", matches);
    observe(step, "scanner_error", scanner_error);
    observe(step, "scanner_version", scanner_version);
    observe(step, "router_version", router_version);
    return true;
}

void stop_workload(void)
{
    stop_scanner();
    stop_router();
    if (lane_pipe[0] != -1) {
        close(lane_pipe[0]);
        close(lane_pipe[1]);
    }
}
