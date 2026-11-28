/* Rehearse recovery with unmodified Mosquitto brokers and fresh MQTT subscribers. */
#include "process.h"
#include "trial.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum message_id { BEFORE_UPGRADE, AFTER_UPGRADE };
static const struct retained_message {
    const char *topic;
    const char *payload;
} messages[] = {
    {"rollout-proof/before", "retained-before-v2"},
    {"rollout-proof/after", "accepted-by-v2-after-upgrade"},
};
static const char *const phases[] = {"v1-baseline", "upgrade", "checkpoint", "rollback", "roll-forward"};
static const char *const hash_program = "/system/rollout-proof/bin/verify-sha";
static const char *binary_dir;
static char scratch[PATH_MAX], config[PATH_MAX], database[PATH_MAX], log_path[PATH_MAX];
static struct sockaddr_in endpoint;
static pid_t broker;
static int broker_version, broker_exit;
static bool ready;
static unsigned publishes[2];
static bool before_matched, after_matched, same_before_restart;
static struct checkpoint {
    dev_t device;
    ino_t inode;
    char digest[65];
} saved;

static int connect_socket(void)
{
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd == -1) {
        return -1;
    }
    const struct timeval timeout = {.tv_sec = 1};
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) == -1 ||
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) == -1 ||
        connect(fd, (struct sockaddr *)&endpoint, sizeof(endpoint)) == -1) {
        close(fd);
        return -1;
    }
    return fd;
}

static bool send_frame(int fd, unsigned char type, const unsigned char *body, size_t length)
{
    unsigned char header[] = {type, (unsigned char)length};
    return length < 128 && transfer_write(fd, header, sizeof(header)) && transfer_write(fd, body, length);
}

static bool read_frame(int fd, unsigned char *type, unsigned char body[128], unsigned char *length)
{
    unsigned char header[2];
    if (!transfer_read(fd, header, sizeof(header)) || header[1] >= 128) {
        return false;
    }
    *type = header[0];
    *length = header[1];
    return transfer_read(fd, body, *length);
}

static int start_session(const char *client)
{
    const unsigned char header[] = {0, 4, 'M', 'Q', 'T', 'T', 4, 2, 0, 5, 0, 10};
    if (strlen(client) != 10) {
        return -1;
    }
    int fd = connect_socket();
    if (fd == -1) {
        return -1;
    }
    unsigned char request[sizeof(header) + 10];
    memcpy(request, header, sizeof(header));
    memcpy(request + sizeof(header), client, 10);
    unsigned char type, reply_length, reply[128];
    if (!send_frame(fd, 0x10, request, sizeof(request)) ||
        !read_frame(fd, &type, reply, &reply_length) || type != 0x20 ||
        reply_length != 2 || reply[0] != 0 || reply[1] != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static void end_session(int fd)
{
    send_frame(fd, 0xe0, NULL, 0);
    close(fd);
}

static bool publish_retained(enum message_id id)
{
    const struct retained_message *message = &messages[id];
    size_t topic_length = strlen(message->topic), payload_length = strlen(message->payload);
    unsigned char publish[128] = {0, (unsigned char)topic_length};
    size_t length = topic_length + payload_length + 4;
    if (length >= sizeof(publish)) {
        return false;
    }
    int fd = start_session("rp-publish");
    if (fd == -1) {
        return false;
    }
    memcpy(publish + 2, message->topic, topic_length);
    publish[topic_length + 3] = 1;
    memcpy(publish + topic_length + 4, message->payload, payload_length);
    unsigned char type, reply_length, reply[128];
    bool stored = send_frame(fd, 0x33, publish, length) &&
        read_frame(fd, &type, reply, &reply_length) && type == 0x40 && reply_length == 2 &&
        reply[0] == 0 && reply[1] == 1;
    end_session(fd);
    if (stored) {
        ++publishes[id];
        dprintf(STDERR_FILENO, "MQTT_RECOVERY_PUBACK broker=v%d topic=%s payload=%s\n",
                broker_version, message->topic, message->payload);
    }
    return stored;
}

static bool read_retained(int fd, enum message_id id, const char *phase)
{
    const struct retained_message *message = &messages[id];
    size_t topic_length = strlen(message->topic), payload_length = strlen(message->payload);
    unsigned char subscribe[128] = {0, 1, 0, (unsigned char)topic_length};
    if (topic_length + 5 >= sizeof(subscribe)) {
        return false;
    }
    memcpy(subscribe + 4, message->topic, topic_length);
    if (!send_frame(fd, 0x82, subscribe, topic_length + 5)) {
        return false;
    }
    bool acknowledged = false, retained = false;
    for (unsigned packet = 0; packet < 2; ++packet) {
        unsigned char type, length, received[128];
        if (!read_frame(fd, &type, received, &length)) {
            return false;
        }
        if (type == 0x90 && length == 3 && received[0] == 0 && received[1] == 1 && received[2] == 0) {
            acknowledged = true;
        } else if (type == 0x31 && length == 2 + topic_length + payload_length &&
                   received[0] == 0 && received[1] == topic_length &&
                   memcmp(received + 2, message->topic, topic_length) == 0 &&
                   memcmp(received + 2 + topic_length, message->payload, payload_length) == 0) {
            retained = true;
            dprintf(STDERR_FILENO, "MQTT_RECOVERY_RETAINED phase=%s pid=%ld broker=v%d topic=%.*s payload=%.*s\n",
                    phase, (long)getpid(), broker_version, (int)topic_length, (const char *)received + 2,
                    (int)payload_length, (const char *)received + 2 + topic_length);
        }
    }
    return acknowledged && retained;
}

static bool observe_retained(enum message_id id, const char *phase)
{
    pid_t subscriber = fork();
    if (subscriber == 0) {
        int fd = start_session("rp-observe");
        if (fd == -1) {
            _exit(1);
        }
        bool matched = read_retained(fd, id, phase);
        end_session(fd);
        _exit(matched ? 0 : 1);
    }
    return subscriber > 0 && wait_for_process(subscriber) == 0;
}

static bool stop_broker(void)
{
    ready = false;
    if (broker <= 0) {
        return true;
    }
    bool signalled = kill(broker, SIGTERM) == 0;
    int result = wait_for_process(broker);
    broker = 0;
    return signalled && result == 0;
}

static bool start_broker(void)
{
    char path[PATH_MAX];
    ready = false;
    broker_exit = 0;
    if (!worker_path(path, sizeof(path), binary_dir, "mosquitto", broker_version)) {
        return false;
    }
    broker = fork();
    if (broker == 0) {
        int log = open(log_path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        if (log >= 0 && dup2(log, STDERR_FILENO) >= 0) {
            close(log);
            execl(path, path, "-c", config, (char *)NULL);
        }
        _exit(127);
    }
    if (broker < 0) {
        return false;
    }
    const struct timespec interval = {.tv_nsec = 20000000};
    for (unsigned attempt = 0; attempt < 75; ++attempt) {
        int status;
        pid_t result = waitpid(broker, &status, WNOHANG);
        if (result == broker) {
            broker = 0;
            if (!WIFEXITED(status) || WEXITSTATUS(status) == 127) {
                return false;
            }
            broker_exit = WEXITSTATUS(status);
            return broker_exit != 0;
        }
        if (result < 0 && errno != EINTR) {
            return false;
        }
        int fd = start_session("rp-observe");
        if (fd >= 0) {
            end_session(fd);
            ready = true;
            return true;
        }
        nanosleep(&interval, NULL);
    }
    return false;
}

static unsigned database_format(void)
{
    FILE *file = fopen(database, "rb");
    if (!file) {
        return 0;
    }
    static const unsigned char magic[15] = {0, 0xb5, 0, 'm', 'o', 's', 'q', 'u', 'i', 't', 't', 'o', ' ', 'd', 'b'};
    unsigned char prefix[sizeof(magic)];
    uint32_t crc, version;
    bool read = fread(prefix, 1, sizeof(prefix), file) == sizeof(prefix) && !memcmp(prefix, magic, sizeof(magic)) &&
        fread(&crc, sizeof(crc), 1, file) == 1 && fread(&version, sizeof(version), 1, file) == 1;
    fclose(file);
    return read ? ntohl(version) : 0;
}

static bool rejected_database(void)
{
    FILE *file = fopen(log_path, "r");
    if (!file) {
        return false;
    }
    bool rejected = false;
    char line[512];
    while (fgets(line, sizeof(line), file)) {
        if (strstr(line, "Unsupported persistent database format")) {
            rejected = true;
            line[strcspn(line, "\r\n")] = '\0';
            dprintf(STDERR_FILENO, "MQTT_RECOVERY_V1_ERROR %s\n", line);
        }
    }
    fclose(file);
    return rejected;
}

static bool inspect_checkpoint(const char *phase, struct checkpoint *checkpoint)
{
    struct stat info;
    FILE *output = tmpfile();
    if (!output) {
        return false;
    }
    char *args[] = {(char *)hash_program, "dgst", "-sha256", "-r", database, NULL};
    bool valid = stat(database, &info) == 0 && run_program(args, output, 2) == 0;
    if (valid) {
        rewind(output);
        valid = fscanf(output, "%64[0-9a-f]", checkpoint->digest) == 1 && strlen(checkpoint->digest) == 64;
    }
    fclose(output);
    if (!valid) {
        return false;
    }
    checkpoint->device = info.st_dev;
    checkpoint->inode = info.st_ino;
    dprintf(STDERR_FILENO, "MQTT_RECOVERY_DATABASE phase=%s format=%u device=%llu inode=%llu sha256=%s path=%s\n",
            phase, database_format(), (unsigned long long)info.st_dev, (unsigned long long)info.st_ino,
            checkpoint->digest, database);
    return true;
}

static bool same_checkpoint(const char *phase)
{
    struct checkpoint current;
    return inspect_checkpoint(phase, &current) && current.device == saved.device &&
        current.inode == saved.inode && strcmp(current.digest, saved.digest) == 0;
}

bool start_workload(const char *binaries, int version)
{
    if (version != 1) {
        return false;
    }
    binary_dir = binaries;
    broker_version = version;
    signal(SIGPIPE, SIG_IGN);
    const char *volume = getenv("ROLLOUT_SCRATCH");
    if (!volume) {
        volume = "/tmp";
    }
    int used = snprintf(scratch, sizeof(scratch), "%s/rollout-mqtt.XXXXXX", volume);
    if (used < 1 || (size_t)used + sizeof("/mosquitto.conf") > sizeof(scratch) || !mkdtemp(scratch)) {
        scratch[0] = '\0';
        return false;
    }
    memcpy(config, scratch, (size_t)used);
    memcpy(config + used, "/mosquitto.conf", sizeof("/mosquitto.conf"));
    memcpy(database, scratch, (size_t)used);
    memcpy(database + used, "/mosquitto.db", sizeof("/mosquitto.db"));
    memcpy(log_path, scratch, (size_t)used);
    memcpy(log_path + used, "/broker.log", sizeof("/broker.log"));

    endpoint.sin_family = AF_INET;
    endpoint.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int reservation = socket(AF_INET, SOCK_STREAM, 0);
    socklen_t size = sizeof(endpoint);
    if (reservation == -1) {
        return false;
    }
    bool reserved = bind(reservation, (struct sockaddr *)&endpoint, size) == 0 &&
        getsockname(reservation, (struct sockaddr *)&endpoint, &size) == 0;
    close(reservation);
    if (!reserved) {
        return false;
    }
    FILE *file = fopen(config, "w");
    if (!file) {
        return false;
    }
    bool written = fprintf(file, "listener %u 127.0.0.1\nallow_anonymous true\nuser root\n"
                           "persistence true\npersistence_location %s/\nautosave_interval 0\n"
                           "log_dest stderr\n", (unsigned)ntohs(endpoint.sin_port), scratch) > 0;
    written = fclose(file) == 0 && written;
    return written && start_broker() && ready && publish_retained(BEFORE_UPGRADE) &&
        stop_broker() && start_broker();
}

bool replace_component(const char *name, int version)
{
    if (version != 2) {
        return false;
    }
    if (strcmp(name, "handoff") == 0 && stop_broker()) {
        broker_version = version;
        return start_broker();
    }
    if (strcmp(name, "checkpoint") == 0 && broker_version == 2 && ready && publish_retained(AFTER_UPGRADE)) {
        before_matched = observe_retained(BEFORE_UPGRADE, phases[2]);
        after_matched = observe_retained(AFTER_UPGRADE, phases[2]);
        return stop_broker() && inspect_checkpoint("before_v1_attempt", &saved);
    }
    if (strcmp(name, "attempt-rollback") == 0 && broker == 0) {
        broker_version = 1;
        return start_broker();
    }
    if (strcmp(name, "recover") == 0 && stop_broker()) {
        same_before_restart = same_checkpoint("before_v2_restart");
        broker_version = version;
        return start_broker();
    }
    return false;
}

bool observe_workload(unsigned step)
{
    unsigned format = database_format();
    bool phase_ok = false, checkpoint_same = false, rejected = false;
    switch (step) {
    case 0:
    case 1:
        before_matched = ready && observe_retained(BEFORE_UPGRADE, phases[step]);
        phase_ok = before_matched && format == 3 && broker_version == (int)step + 1;
        break;
    case 2:
        phase_ok = before_matched && after_matched && format == 4 && saved.digest[0] && broker == 0;
        break;
    case 3: {
        before_matched = after_matched = false;
        int fd = start_session("rp-observe");
        if (fd >= 0) {
            end_session(fd);
        }
        rejected = rejected_database();
        checkpoint_same = same_checkpoint("after_v1_rejection");
        phase_ok = broker_version == 1 && !ready && broker_exit == 1 && rejected && fd == -1 &&
            format == 4 && checkpoint_same;
        observe(step, "subscriber_could_connect", fd >= 0);
        break;
    }
    case 4:
        before_matched = ready && observe_retained(BEFORE_UPGRADE, phases[step]);
        after_matched = ready && observe_retained(AFTER_UPGRADE, phases[step]);
        checkpoint_same = same_before_restart && same_checkpoint("after_v2_restart");
        phase_ok = broker_version == 2 && ready && before_matched && after_matched &&
            format == 4 && checkpoint_same;
        break;
    default:
        return false;
    }
    observe(step, "phase_ok", phase_ok && publishes[BEFORE_UPGRADE] == 1 &&
            publishes[AFTER_UPGRADE] == (step >= 2 ? 1U : 0U));
    observe(step, "broker_ready", ready);
    observe(step, "retained_before_match", before_matched);
    observe(step, "retained_after_match", after_matched);
    observe(step, "broker_version", broker_version);
    observe(step, "saved_db_format", format);
    observe(step, "broker_exit", broker_exit);
    observe(step, "unsupported_database", rejected);
    observe(step, "same_checkpoint", checkpoint_same);
    observe(step, "publishes_before", publishes[BEFORE_UPGRADE]);
    observe(step, "publishes_after", publishes[AFTER_UPGRADE]);
    return true;
}

void stop_workload(void)
{
    stop_broker();
    if (scratch[0]) {
        char temporary[PATH_MAX + sizeof(".new")];
        snprintf(temporary, sizeof(temporary), "%s.new", database);
        unlink(temporary);
        unlink(database);
        unlink(config);
        unlink(log_path);
        rmdir(scratch);
    }
}
