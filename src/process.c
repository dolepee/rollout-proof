#include "process.h"

#include <errno.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

bool transfer_read(int fd, void *buffer, size_t length)
{
    unsigned char *bytes = buffer;
    while (length > 0) {
        ssize_t count = read(fd, bytes, length);
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count <= 0) {
            return false;
        }
        bytes += count;
        length -= (size_t)count;
    }
    return true;
}

bool transfer_write(int fd, const void *buffer, size_t length)
{
    const unsigned char *bytes = buffer;
    while (length > 0) {
        ssize_t count = write(fd, bytes, length);
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count <= 0) {
            return false;
        }
        bytes += count;
        length -= (size_t)count;
    }
    return true;
}

static int child_status(int status)
{
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

int wait_for_process(pid_t child)
{
    int status;
    pid_t result;
    do {
        result = waitpid(child, &status, 0);
    } while (result == -1 && errno == EINTR);
    return result == child ? child_status(status) : -1;
}

int run_child(char *const argv[], FILE *output)
{
    pid_t child = fork();
    if (child < 0) {
        return -1;
    }
    if (child == 0) {
        if (output && dup2(fileno(output), STDOUT_FILENO) == -1) {
            _exit(126);
        }
        execv(argv[0], argv);
        _exit(127);
    }
    return wait_for_process(child);
}

int run_program(char *const argv[], FILE *output, unsigned timeout_seconds)
{
    struct timespec started;
    if (clock_gettime(CLOCK_MONOTONIC, &started) == -1 || fflush(NULL) == EOF) {
        return -1;
    }
    pid_t child = fork();
    if (child < 0) {
        return -1;
    }
    if (child == 0) {
        if (setpgid(0, 0) == -1 || (output && dup2(fileno(output), STDOUT_FILENO) == -1)) {
            _exit(126);
        }
        execv(argv[0], argv);
        _exit(127);
    }

    for (;;) {
        int status;
        pid_t result = waitpid(child, &status, WNOHANG);
        if (result == child) {
            return child_status(status);
        }
        if (result == -1 && errno != EINTR) {
            return -1;
        }
        struct timespec now;
        if (clock_gettime(CLOCK_MONOTONIC, &now) == -1 ||
            now.tv_sec - started.tv_sec >= (time_t)timeout_seconds) {
            kill(-child, SIGKILL);
            kill(child, SIGKILL);
            wait_for_process(child);
            return -1;
        }
        const struct timespec pause = {.tv_nsec = 5000000};
        nanosleep(&pause, NULL);
    }
}
