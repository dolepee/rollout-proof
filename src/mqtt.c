/* Exercise the unmodified Mosquitto broker over loopback using ordinary MQTT packets. */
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
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static const char topic[] = "rollout-proof/retained";
static const char payload[] = "retained-from-before-the-release";
static const char *binary_dir;
static char scratch[PATH_MAX], config[PATH_MAX], database[PATH_MAX], log_path[PATH_MAX];
static struct sockaddr_in endpoint;
static pid_t broker;
static int broker_version, subscriber_version, broker_exit;
static bool ready;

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

static int start_session(int version)
{
    static const unsigned char mqtt31[] = {0, 6, 'M', 'Q', 'I', 's', 'd', 'p', 3};
    static const unsigned char mqtt311[] = {0, 4, 'M', 'Q', 'T', 'T', 4};
    static const unsigned char identity[] = {2, 0, 5, 0, 7, 'r', 'o', 'l', 'l', 'o', 'u', 't'};
    int fd = connect_socket();
    if (fd == -1) {
        return -1;
    }
    const unsigned char *protocol = version == 1 ? mqtt31 : mqtt311;
    size_t length = version == 1 ? sizeof(mqtt31) : sizeof(mqtt311);
    unsigned char request[sizeof(mqtt31) + sizeof(identity)];
    memcpy(request, protocol, length);
    memcpy(request + length, identity, sizeof(identity));
    unsigned char type, reply_length, reply[128];
    if (!send_frame(fd, 0x10, request, length + sizeof(identity)) ||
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

static bool seed_retained(void)
{
    int fd = start_session(2);
    if (fd == -1) {
        return false;
    }
    unsigned char publish[2 + sizeof(topic) - 1 + 2 + sizeof(payload) - 1] = {0, sizeof(topic) - 1};
    memcpy(publish + 2, topic, sizeof(topic) - 1);
    publish[sizeof(topic) + 2] = 1;
    memcpy(publish + sizeof(topic) + 3, payload, sizeof(payload) - 1);
    unsigned char type, length, reply[128];
    bool stored = send_frame(fd, 0x33, publish, sizeof(publish)) &&
        read_frame(fd, &type, reply, &length) && type == 0x40 && length == 2 && reply[0] == 0 && reply[1] == 1;
    end_session(fd);
    return stored;
}

static bool read_retained(int fd)
{
    unsigned char subscribe[2 + 2 + sizeof(topic) - 1 + 1] = {0, 1, 0, sizeof(topic) - 1};
    memcpy(subscribe + 4, topic, sizeof(topic) - 1);
    if (!send_frame(fd, 0x82, subscribe, sizeof(subscribe))) {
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
        } else if (type == 0x31 && length == 2 + sizeof(topic) - 1 + sizeof(payload) - 1 &&
                   received[0] == 0 && received[1] == sizeof(topic) - 1 &&
                   memcmp(received + 2, topic, sizeof(topic) - 1) == 0 &&
                   memcmp(received + sizeof(topic) + 1, payload, sizeof(payload) - 1) == 0) {
            retained = true;
        }
    }
    return acknowledged && retained;
}

static bool stop_broker(void)
{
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
        int fd = start_session(2);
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
        rejected |= strstr(line, "Unsupported persistent database format") != NULL;
    }
    fclose(file);
    return rejected;
}

bool start_workload(const char *binaries, int version)
{
    binary_dir = binaries;
    broker_version = subscriber_version = version;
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
    return written && start_broker() && ready && seed_retained() && stop_broker() && database_format() &&
        start_broker();
}

bool replace_component(const char *name, int version)
{
    if (strcmp(name, "subscriber") == 0) {
        subscriber_version = version;
        return true;
    }
    if (strcmp(name, "broker") == 0 && stop_broker()) {
        broker_version = version;
        return start_broker();
    }
    return false;
}

bool observe_workload(unsigned step)
{
    int fd = ready ? start_session(subscriber_version) : -1;
    bool retained = fd >= 0 && read_retained(fd);
    if (fd >= 0) {
        end_session(fd);
    }
    observe(step, "broker_ready", ready);
    observe(step, "subscriber_connected", fd >= 0);
    observe(step, "retained_match", retained);
    observe(step, "broker_version", broker_version);
    observe(step, "subscriber_protocol", subscriber_version == 1 ? 3 : 4);
    observe(step, "saved_db_format", database_format());
    observe(step, "broker_exit", broker_exit);
    observe(step, "unsupported_database", broker_exit && rejected_database());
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
