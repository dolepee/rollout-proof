#include "process.h"

#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

enum {
    HEARTBEAT = _PULSE_CODE_MINAVAIL, COMPLETED, CHECK_DEADLINE,
    UNIT_MILLISECONDS = 650, CHECK_MILLISECONDS = 25,
    LEGACY_HEARTBEAT_MINIMUM = 200, INITIAL_DEADLINE = 400, MINIMUM_ADAPTIVE_DEADLINE = 150
};

static bool start_pulse_timer(timer_t *timer, int connection, int code, unsigned period)
{
    struct sigevent pulse;
    SIGEV_PULSE_INIT(&pulse, connection, SIGEV_PULSE_PRIO_INHERIT, code, 0);
    struct timespec interval = {.tv_sec = period / 1000, .tv_nsec = (period % 1000) * 1000000L};
    struct itimerspec schedule = {.it_interval = interval, .it_value = interval};
    if (timer_create(CLOCK_MONOTONIC, &pulse, timer) == -1) {
        return false;
    }
    if (timer_settime(*timer, 0, &schedule, NULL) == -1) {
        timer_delete(*timer);
        return false;
    }
    return true;
}

#ifdef HEARTBEAT_WORKER

int main(int argc, char **argv)
{
    if (argc != 4) {
        return EXIT_FAILURE;
    }
    int connection = ConnectAttach(0, getppid(), atoi(argv[1]), _NTO_SIDE_CHANNEL, 0);
    int unit = atoi(argv[3]);
    timer_t heartbeat;
    unsigned period = HEARTBEAT_VERSION == 1 ? 250 : 50;
    if (connection == -1 || unit < 1 || !start_pulse_timer(&heartbeat, connection, HEARTBEAT, period)) {
        return EXIT_FAILURE;
    }
    struct timespec remaining = {.tv_nsec = UNIT_MILLISECONDS * 1000000L};
    while (nanosleep(&remaining, &remaining) == -1) {
        if (errno != EINTR) {
            return EXIT_FAILURE;
        }
    }
    timer_delete(heartbeat);
    FILE *ledger = fopen(argv[2], "a");
    if (!ledger) {
        return EXIT_FAILURE;
    }
    bool saved = fprintf(ledger, "%d\n", unit) > 0 && fflush(ledger) == 0 && fsync(fileno(ledger)) == 0;
    saved = fclose(ledger) == 0 && saved;
    bool complete = saved && MsgSendPulse(connection, -1, COMPLETED, unit) == 0;
    ConnectDetach(connection);
    return complete ? EXIT_SUCCESS : EXIT_FAILURE;
}

#else

struct result {
    unsigned acks;
    unsigned restarts;
    unsigned kills;
    unsigned pulses;
    unsigned ignored;
};

static long now_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) == -1) {
        return -1;
    }
    return now.tv_sec * 1000L + now.tv_nsec / 1000000L;
}

static pid_t start_worker(int channel, char *const arguments[])
{
    char channel_id[24];
    snprintf(channel_id, sizeof(channel_id), "%d", channel);
    pid_t worker = fork();
    if (worker == 0) {
        execl(arguments[0], arguments[0], channel_id, arguments[1], arguments[2], (char *)NULL);
        _exit(127);
    }
    return worker;
}

static bool monitor(int channel, char *const arguments[], struct result *result)
{
    for (unsigned attempt = 0; attempt < 2; ++attempt) {
        long accepted = now_ms();
        if (accepted < 0) {
            return false;
        }
        pid_t worker = start_worker(channel, arguments);
        if (worker < 0) {
            return false;
        }
        long interval_limit = INITIAL_DEADLINE;
        long raw = -1;
        for (;;) {
            struct _pulse pulse;
            int receipt = MsgReceivePulse(channel, &pulse, sizeof(pulse), NULL);
            long now = now_ms();
            if (receipt < 0 || now < 0) {
                kill(worker, SIGKILL);
                wait_for_process(worker);
                return false;
            }
            if (pulse.code == COMPLETED) {
                result->acks += pulse.value.sival_int == atoi(arguments[2]);
                return wait_for_process(worker) == 0;
            }
            if (pulse.code == HEARTBEAT) {
                long gap = raw < 0 ? 0 : now - raw;
                ++result->pulses;
                if (HEARTBEAT_VERSION == 1 && raw >= 0 && gap < LEGACY_HEARTBEAT_MINIMUM) {
                    // The old watchdog treats a run of too-close pulses as noise.
                    ++result->ignored;
                } else {
                    accepted = now;
                    if (HEARTBEAT_VERSION == 2 && raw >= 0) {
                        interval_limit = gap * 3 > MINIMUM_ADAPTIVE_DEADLINE ? gap * 3 : MINIMUM_ADAPTIVE_DEADLINE;
                    }
                }
                raw = now;
            }
            if (pulse.code == CHECK_DEADLINE && now - accepted >= interval_limit) {
                bool killed = kill(worker, SIGKILL) == 0;
                if (wait_for_process(worker) != -1 || !killed) {
                    return false;
                }
                ++result->kills;
                break;
            }
        }
        if (attempt == 0) {
            ++result->restarts;
        }
    }
    return true;
}

int main(int argc, char **argv)
{
    if (argc != 4) {
        return EXIT_FAILURE;
    }
    int channel = ChannelCreate(0);
    if (channel == -1) {
        return EXIT_FAILURE;
    }
    int connection = ConnectAttach(0, 0, channel, _NTO_SIDE_CHANNEL, 0);
    timer_t deadline;
    if (connection == -1 || !start_pulse_timer(&deadline, connection, CHECK_DEADLINE, CHECK_MILLISECONDS)) {
        return EXIT_FAILURE;
    }
    struct result result = {0};
    bool complete = monitor(channel, argv + 1, &result);
    timer_delete(deadline);
    ConnectDetach(connection);
    ChannelDestroy(channel);
    if (!complete) {
        return EXIT_FAILURE;
    }
    printf("%u %u %u %u %u\n", result.acks, result.restarts, result.kills, result.pulses, result.ignored);
    return EXIT_SUCCESS;
}

#endif
